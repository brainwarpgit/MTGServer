#include "gtest/gtest.h"
#include "pathfinding/recast/DetourNavMeshBuilder.h"
#include "server/zone/ActiveAreaQuadTree.h"
#include "server/zone/GroundZone.h"
#include "server/zone/ZoneProcessServer.h"
#include "server/zone/managers/collision/CollisionManager.h"
#include "server/zone/managers/collision/PathFinderManager.h"
#include "templates/appearance/FloorMesh.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <vector>

namespace {
// One waypoint per square of a two-metre-wide corridor. Build an in-memory
// floor file so the tests use the production graph, AABB tree and triangles.
// Omitting the links at a square boundary leaves two disconnected rooms.
void makeCorridor(FloorMesh& floor, int squares, int split = -1, bool oneWay = false) {
	ObjectOutputStream data;
	auto chunk = [&](uint32 tag, auto write) {
		data.writeInt(htonl(tag));
		const int offset = data.size();
		data.writeInt(0);
		write();
		data.writeInt(offset, htonl(data.size() - offset - 4));
	};
	auto form = [&](uint32 tag, auto write) {
		chunk('FORM', [&] {
			data.writeInt(htonl(tag));
			write();
		});
	};
	auto geometry = [&] {
		chunk('VERT', [&] {
			data.writeInt(2 * (squares + 1));
			for (int i = 0; i <= squares; ++i) {
				for (float y : {0.f, 2.f}) {
					data.writeFloat(2.f * i);
					data.writeFloat(0.f);
					data.writeFloat(y);
				}
			}
		});
		chunk('TRIS', [&] {
			data.writeInt(2 * squares);
			for (int i = 0; i < 2 * squares; ++i) {
				const int left = i > 0 && i != 2 * split ? i - 1 : -1;
				const int right = i + 1 < 2 * squares && (oneWay || i + 1 != 2 * split) ? i + 1 : -1;
				// Counterclockwise in model space, with consecutive triangle IDs.
				for (int vertex : {i + (i % 2), i + 1 - (i % 2), i + 2})
					data.writeInt(vertex);
				data.writeInt(i);
				for (int adjacent : {left, i % 2 ? -1 : right, i % 2 ? right : -1})
					data.writeInt(adjacent);
				for (float normal : {0.f, 1.f, 0.f})
					data.writeFloat(normal);
				data.writeInt(0); // Three edge flags and the non-solid byte
				data.writeInt(0); // Tag
				for (int j = 0; j < 3; ++j)
					data.writeInt(-1); // No portals
			}
		});
		chunk('BEDG', [&] { data.writeInt(0); });
	};
	auto graph = [&] {
		chunk('META', [&] { data.writeInt(0); });
		chunk('PNOD', [&] {
			data.writeInt(squares);
			for (int i = 0; i < squares; ++i) {
				data.writeInt(i);
				data.writeInt(0);
				data.writeInt(-1);
				data.writeInt(PathNode::CellWaypoint);
				data.writeFloat(2.f * i + 0.5f);
				data.writeFloat(0.f);
				data.writeFloat(0.5f);
				data.writeFloat(0.5f);
			}
		});
		for (uint32 tag : {'PEDG', 'ECNT', 'ESTR'})
			chunk(tag, [&] { data.writeInt(0); });
	};
	form('FLOR', [&] {
		form('0006', [&] {
			geometry();
			form('PGRF', [&] { form('0001', graph); });
		});
	});
	IffStream file;
	file.parseChunks(reinterpret_cast<uint8*>(data.getBuffer()), data.size(), "corridor.flr");
	floor.readObject(&file);
}

TEST(PathPerformance, NearestWaypointHonorsReachabilityOrderAndDistanceLimit) {
	FloorMesh floor;
	makeCorridor(floor, 8, 4);
	ASSERT_NE(nullptr, floor.getPathGraph());
	const auto& nodes = *floor.getPathGraph()->getPathNodes();
	ASSERT_EQ(8, nodes.size());
	for (int i = 0; i < nodes.size(); ++i)
		ASSERT_EQ(floor.getTriangle(2 * i), CollisionManager::getTriangle(nodes.get(i)->getPosition(), &floor));

	auto nearest = [&](int from, float x) {
		return CollisionManager::findNearestPathNode(floor.getTriangle(from), &floor, Vector3(x, 0.5f, 0.f));
	};
	EXPECT_EQ(nodes.get(0), nearest(0, 0.5f));
	EXPECT_EQ(nodes.get(1), nearest(7, 3.5f)); // Equal distances pick the earlier node.
	EXPECT_EQ(nodes.get(3), nearest(0, 14.5f)); // Closer candidates are across the gap.
	EXPECT_EQ(nodes.get(4), nearest(15, 0.5f));
	EXPECT_EQ(nodes.get(7), nearest(8, 14.5f));
	EXPECT_EQ(nullptr, nearest(0, 200.f));
	EXPECT_EQ(nullptr, nearest(8, -120.f)); // Only unreachable nodes satisfy the cutoff.
	// Exactly 120² + 40² is outside the original strict squared-distance limit.
	EXPECT_EQ(nullptr, CollisionManager::findNearestPathNode(floor.getTriangle(0), &floor, Vector3(-119.5f, -39.5f, 0.f)));
	EXPECT_EQ(nodes.get(0), CollisionManager::findNearestPathNode(floor.getTriangle(0), &floor, Vector3(-119.5f, -39.f, 0.f)));
}

TEST(PathPerformance, WaypointSearchFollowsOnlyOutgoingEdges) {
	FloorMesh floor;
	makeCorridor(floor, 8, 4, true);
	const auto& nodes = *floor.getPathGraph()->getPathNodes();
	for (int from = 0; from < floor.getTriangleCount(); ++from) {
		for (int to = 0; to < nodes.size(); ++to) {
			const auto* match = CollisionManager::findNearestPathNode(floor.getTriangle(from), &floor, nodes.get(to)->getPosition());
			EXPECT_EQ(nodes.get(from >= 8 && to < 4 ? 4 : to), match);
		}
	}
}

TEST(ServerBenchmarks, DISABLED_IndoorPathNode) {
	using namespace std::chrono;
	for (int count : {1, 8, 32}) {
		for (bool split : {false, true}) {
			if (count == 1 && split)
				continue;
			FloorMesh floor;
			makeCorridor(floor, count, split ? count / 2 : -1);
			const auto& nodes = *floor.getPathGraph()->getPathNodes();
			std::array<double, 11> samples;
			const int iterations = 4096 / count;
			for (auto& sample : samples) {
				int correct = 0;
				const auto begin = steady_clock::now();
				for (int i = 0; i < iterations; ++i) {
					const int target = i % count;
					const auto* node = CollisionManager::findNearestPathNode(floor.getTriangle(0), &floor, nodes.get(target)->getPosition());
					const int expected = split && target >= count / 2 ? count / 2 - 1 : target;
					correct += node == nodes.get(expected);
				}
				sample = duration<double, std::nano>(steady_clock::now() - begin).count() / iterations;
				ASSERT_EQ(iterations, correct);
			}
			std::sort(samples.begin(), samples.end());
			std::printf("Indoor waypoint (%d nodes, %s) median %.2f ns/op\n", count, split ? "split" : "connected", samples[5]);
		}
	}
}

// Three rows of sloping quads around an unwalkable 16 m building footprint.
template<int columns = 3>
dtNavMesh* buildSlope() {
	constexpr int stride = columns + 1;
	constexpr int quads = 3 * columns - 1;
	unsigned short vertices[4 * stride * 3];
	for (int i = 0; i < 4 * stride; ++i) {
		vertices[3 * i] = 16 * (i % stride);
		vertices[3 * i + 1] = i % stride;
		vertices[3 * i + 2] = 16 * (i / stride);
	}
	unsigned short polygons[quads * 8];
	unsigned short flags[quads];
	unsigned char areas[quads]{};
	auto polygon = [](int x, int z) -> unsigned short {
		if (x < 0 || x >= columns || z < 0 || z > 2 || (x == 1 && z == 1))
			return 0xffff;
		int i = x + columns * z;
		return i > columns + 1 ? i - 1 : i;
	};
	for (int z = 0; z < 3; ++z) {
		for (int x = 0; x < columns; ++x) {
			const auto i = polygon(x, z);
			if (i == 0xffff)
				continue;
			const int v = x + stride * z;
			auto p = polygons + 8 * i;
			p[0] = v;
			p[1] = v + stride;
			p[2] = v + stride + 1;
			p[3] = v + 1;
			p[4] = polygon(x - 1, z);
			p[5] = polygon(x, z + 1);
			p[6] = polygon(x + 1, z);
			p[7] = polygon(x, z - 1);
			flags[i] = SAMPLE_POLYFLAGS_WALK;
		}
	}
	dtNavMeshCreateParams params{};
	params.verts = vertices;
	params.vertCount = 4 * stride;
	params.polys = polygons;
	params.polyFlags = flags;
	params.polyAreas = areas;
	params.polyCount = quads;
	params.nvp = 4;
	params.bmin[0] = -8 * columns;
	params.bmin[2] = -24;
	params.bmax[0] = 8 * columns;
	params.bmax[2] = 24;
	params.bmax[1] = stride;
	params.cs = params.ch = 1;
	params.walkableHeight = 2;
	params.walkableClimb = 1;
	params.buildBvTree = true;

	unsigned char* data = nullptr;
	int length = 0;
	if (!dtCreateNavMeshData(&params, &data, &length))
		return nullptr;
	auto mesh = dtAllocNavMesh();
	if (!mesh || dtStatusFailed(mesh->init(data, length, DT_TILE_FREE_DATA))) {
		dtFree(data);
		dtFreeNavMesh(mesh);
		return nullptr;
	}
	return mesh;
}

// Exercise real quadtree lookups without loading a planet or game data. The
// mesh-center floor probe visits these entries and uses the no-planet fallback.
class PathScene {
	Reference<ZoneProcessServer*> process = new ZoneProcessServer(static_cast<ZoneServer*>(nullptr));
	std::vector<Reference<TreeEntry*>> entries;

public:
	Reference<GroundZone*> zone = new GroundZone(process, "PathBench");
	Reference<NavArea*> area = new NavArea();
	WorldCoordinates start{Vector3(-16, 0, 0.5f), nullptr};
	WorldCoordinates end{Vector3(16, 0, 2.5f), nullptr};
	PathFinderManager manager;

	PathScene() {
		zone->_setObjectID(1);
		area->_setObjectID(2);
		area->initializeContainerObjectsMap();
		area->initializePosition(0.f, 0.f, 0.f);
		area->setRadius(40);
		area->setZone(zone);
		for (int i = 0; i < 128; ++i) {
			Reference<TreeEntry*> obj = new TreeEntry();
			obj->_setObjectID(3 + i);
			obj->initializePosition(i % 16 - 8, 0, i / 16 - 4);
			zone->insert(obj);
			entries.push_back(obj);
		}
	}

	void addMesh(dtNavMesh* mesh = buildSlope()) {
		ASSERT_NE(nullptr, mesh);
		area->getNavMesh()->setDetourNavMesh(mesh);
		zone->getActiveAreaTree()->insert(area.get());
	}

	~PathScene() {
		zone->getActiveAreaTree()->remove(area.get());
		area->setZone(nullptr);
		for (auto& obj : entries)
			zone->remove(obj);
	}
};

TEST(PathPerformance, LongDetourPreservesEveryCrossingAndExistingPoints) {
	PathScene scene;
	scene.area->setRadius(512);
	scene.addMesh(buildSlope<33>());
	const Vector3 start(-256, 16, 0.5f);
	const Vector3 end(256, 16, 32.5f);
	for (bool prefix : {false, true}) {
		Vector<WorldCoordinates> path;
		if (prefix)
			path.add(scene.start);

		float length = 0;
		ASSERT_TRUE(scene.manager.getRecastPath(start, end, scene.area, &path, length, false));
		ASSERT_EQ(34 + int(prefix), path.size());
		if (prefix)
			EXPECT_EQ(scene.start.getPoint(), path.front().getPoint());
		EXPECT_EQ(start, path.get(prefix).getPoint());
		EXPECT_EQ(end, path.back().getPoint());
		for (int i = 0; i < 32; ++i) {
			const auto& point = path.get(int(prefix) + 1 + i);
			EXPECT_NEAR(-248.f + 16 * i, point.getX(), 0.0001f);
			EXPECT_NEAR(16.f, point.getY(), 0.0001f);
			EXPECT_NEAR(1.f + i, point.getZ(), 0.0001f);
		}
	}
}

TEST(ServerBenchmarks, DISABLED_DetourCrossings) {
	using namespace std::chrono;
	PathScene scene;
	scene.area->setRadius(512);
	scene.addMesh(buildSlope<33>());
	const Vector3 start(-256, 16, 0.5f);
	for (int count : {2, 32}) {
		const Vector3 end(-256 + 16 * count, 16, 0.5f + count);
		const int iterations = 16000 / count;
		std::array<double, 11> samples;
		for (auto& sample : samples) {
			int points = 0;
			const auto before = steady_clock::now();
			for (int i = 0; i < iterations; ++i) {
				Vector<WorldCoordinates> path;
				float length = 0;
				if (scene.manager.getRecastPath(start, end, scene.area, &path, length, false))
					points += path.size();
			}
			sample = duration<double, std::nano>(steady_clock::now() - before).count() / iterations;
			ASSERT_EQ(iterations * (count + 2), points);
		}
		std::sort(samples.begin(), samples.end());
		std::printf("Detour route (%d crossings) median %.2f ns/op\n", count, samples[5]);
	}
}

TEST(PathPerformance, DetourOnSlope) {
	PathScene scene;
	scene.addMesh();
	UniqueReference<Vector<WorldCoordinates>*> path(scene.manager.findPath(scene.start, scene.end, scene.zone));
	ASSERT_NE(nullptr, path.get());
	ASSERT_EQ(4, path->size());
	EXPECT_FLOAT_EQ(-8, path->get(1).getX());
	EXPECT_FLOAT_EQ(-8, path->get(1).getY());
	EXPECT_FLOAT_EQ(8, path->get(2).getX());
	EXPECT_FLOAT_EQ(-8, path->get(2).getY());
	for (const auto& coord : *path.get())
		EXPECT_FLOAT_EQ((coord.getX() + 24) / 16.f, coord.getZ());

	Vector<WorldCoordinates> ends;
	ends.add(WorldCoordinates(Vector3(16, -6, 2.5f), nullptr));
	ends.add(scene.end);
	UniqueReference<Vector<WorldCoordinates>*> best(scene.manager.findPathFromWorldToWorld(scene.start, ends, scene.zone, true));
	ASSERT_NE(nullptr, best.get());
	ASSERT_EQ(path->size(), best->size());
	for (int i = 0; i < path->size(); ++i)
		EXPECT_EQ(path->get(i).getPoint(), best->get(i).getPoint());

	scene.zone->getActiveAreaTree()->remove(scene.area.get());
	UniqueReference<Vector<WorldCoordinates>*> open(scene.manager.findPathFromWorldToWorld(scene.start, ends, scene.zone, true));
	ASSERT_NE(nullptr, open.get());
	ASSERT_EQ(2, open->size());
	EXPECT_EQ(scene.start.getPoint(), open->get(0).getPoint());
	EXPECT_EQ(ends.get(0).getPoint(), open->get(1).getPoint());
}

TEST(PathPerformance, MeshBoundaryMatchesOrderedHits) {
	PathScene scene;
	Vector<WorldCoordinates> ends;
	EXPECT_EQ(nullptr, scene.manager.findPathFromWorldToWorld(scene.start, ends, scene.zone, true));

	SortedVector<ManagedReference<NavArea*>> areas;
	areas.put(scene.area.get());
	const Vector3 start(-60, 0, 0);
	for (float x : {-55.f, 0.f, 60.f}) {
		const Vector3 target(x, 0, 0);
		SortedVector<NavCollision*> collisions;
		scene.manager.getNavMeshCollisions(&collisions, &areas, start, target);
		EXPECT_EQ(x < 0 ? 0 : x == 0 ? 1 : 2, collisions.size());
		EXPECT_EQ(!collisions.isEmpty(), scene.manager.hasNavMeshCollision(areas, start, target));
		for (auto* collision : collisions)
			delete collision;
	}
	EXPECT_FALSE(scene.manager.hasNavMeshCollision(areas, scene.start.getPoint(), scene.end.getPoint()));
}

TEST(ServerBenchmarks, DISABLED_WorldPathCrossing) {
	using namespace std::chrono;
	PathScene scene;
	SortedVector<ManagedReference<NavArea*>> areas;
	areas.put(scene.area.get());
	const Vector3 start(-60, 0, 0);
	const Vector3 end(60, 0, 0);
	std::array<double, 11> samples;
	const int iterations = 2000;
	for (auto& sample : samples) {
		int total = 0;
		auto begin = steady_clock::now();
		for (int i = 0; i < iterations; ++i) {
			total += scene.manager.hasNavMeshCollision(areas, start, end);
		}
		sample = duration<double, std::nano>(steady_clock::now() - begin).count() / iterations;
		ASSERT_EQ(iterations, total);
	}
	std::sort(samples.begin(), samples.end());
	std::printf("Mesh boundary test median %.2f ns/op\n", samples[5]);
}

TEST(ServerBenchmarks, DISABLED_WorldPath) {
	using namespace std::chrono;
	PathScene scene;
	for (const bool mesh : {false, true}) {
		if (mesh)
			scene.addMesh();
		for (int count : {1, 8}) {
			Vector<WorldCoordinates> ends;
			for (int i = 0; i < count; ++i)
				ends.add(WorldCoordinates(Vector3(16, i, 2.5f), nullptr));
			auto run = [&]() {
				UniqueReference<Vector<WorldCoordinates>*> path(count == 1
					? scene.manager.findPath(scene.start, scene.end, scene.zone)
					: scene.manager.findPathFromWorldToWorld(scene.start, ends, scene.zone, true));
				return path->size();
			};
			const int points = run();
			ASSERT_GE(points, mesh ? 3 : 2);
			const int iterations = mesh ? 2000 / count : 20000 / count;
			std::array<double, 11> samples;
			for (auto& sample : samples) {
				int total = 0;
				auto start = steady_clock::now();
				for (int i = 0; i < iterations; ++i)
					total += run();
				sample = duration<double, std::nano>(steady_clock::now() - start).count() / iterations;
				ASSERT_EQ(total, points * iterations);
			}
			std::sort(samples.begin(), samples.end());
			std::printf("World path (%s, %d targets) median %.2f ns/op\n", mesh ? "slope" : "open", count, samples[5]);
		}
	}
}
} // namespace

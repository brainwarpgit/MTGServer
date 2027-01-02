#include "gtest/gtest.h"
#include "pathfinding/recast/DetourNavMeshBuilder.h"
#include "server/zone/ActiveAreaQuadTree.h"
#include "server/zone/GroundZone.h"
#include "server/zone/ZoneProcessServer.h"
#include "server/zone/managers/collision/PathFinderManager.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <vector>

namespace {
// Eight connected sloping quads around an unwalkable 16 m building footprint.
dtNavMesh* buildSlope() {
	unsigned short vertices[16 * 3];
	for (int i = 0; i < 16; ++i) {
		vertices[3 * i] = 16 * (i % 4);
		vertices[3 * i + 1] = i % 4;
		vertices[3 * i + 2] = 16 * (i / 4);
	}
	unsigned short polygons[8 * 8];
	unsigned short flags[8];
	unsigned char areas[8]{};
	auto polygon = [](int x, int z) -> unsigned short {
		if (x < 0 || x > 2 || z < 0 || z > 2 || (x == 1 && z == 1))
			return 0xffff;
		int i = x + 3 * z;
		return i > 4 ? i - 1 : i;
	};
	for (int z = 0; z < 3; ++z) {
		for (int x = 0; x < 3; ++x) {
			const auto i = polygon(x, z);
			if (i == 0xffff)
				continue;
			const int v = x + 4 * z;
			auto p = polygons + 8 * i;
			p[0] = v;
			p[1] = v + 4;
			p[2] = v + 5;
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
	params.vertCount = 16;
	params.polys = polygons;
	params.polyFlags = flags;
	params.polyAreas = areas;
	params.polyCount = 8;
	params.nvp = 4;
	params.bmin[0] = params.bmin[2] = -24;
	params.bmax[0] = params.bmax[2] = 24;
	params.bmax[1] = 4;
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

	void addMesh() {
		auto mesh = buildSlope();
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

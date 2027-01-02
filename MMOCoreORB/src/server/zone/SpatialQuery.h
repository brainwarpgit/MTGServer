#ifndef SERVER_ZONE_SPATIALQUERY_H_
#define SERVER_ZONE_SPATIALQUERY_H_

#include "server/zone/TreeEntry.h"
#include <algorithm>
#include <boost/container/small_vector.hpp>
#include <boost/sort/spreadsort/integer_sort.hpp>
#include <typeinfo>

namespace server {
namespace zone {

struct RadiusHit {
	uint64 id;
	TreeEntry* entry;
	int order;
};

using RadiusHits = boost::container::small_vector<RadiusHit, 32>;

// Share one sorter between ground and space and both output types.
// Spreadsort pays off on large sets. Keep std::sort for smaller queries
// where the integer sorter would fall back to a different comparison sort.
inline void sortRadiusHits(RadiusHits& hits) {
	auto byID = [](const RadiusHit& a, const RadiusHit& b) { return a.id < b.id; };
	if (hits.size() >= 1024) {
		auto shift = [](const RadiusHit& hit, unsigned bits) { return hit.id >> bits; };
		boost::sort::spreadsort::integer_sort(hits.begin(), hits.end(), shift, byID);
	} else {
		std::sort(hits.begin(), hits.end(), byID);
	}
}

// The caller holds the spatial tree read lock throughout traversal and
// materialization. Traversal reports hits in the tree's original order.
template<class Output, class Traverse>
int collectRadiusResults(Output& objects, Traverse traverse) {
	// A subclass may override put or compare. Existing contents also need
	// the normal insertion path to merge results with the caller's entries.
	auto insert = [&](TreeEntry* entry) { objects.put(entry); };
	if (!objects.isEmpty() || typeid(objects) != typeid(Output))
		return traverse(insert);

	// Both TreeEntry and ManagedReference order by object ID. The tree
	// read lock keeps entries alive while we sort, so each managed result
	// only needs to acquire its reference once, in its final position.
	RadiusHits hits;
	auto collect = [&](TreeEntry* entry) {
		hits.push_back({entry->_getObjectID(), entry, static_cast<int>(hits.size())});
	};
	try {
		traverse(collect);
	} catch (...) {
		// Keep partial results just as incremental insertion did.
		for (const auto& hit : hits)
			insert(hit.entry);
		throw;
	}

	sortRadiusHits(hits);
	auto sameID = [](const RadiusHit& a, const RadiusHit& b) { return a.id == b.id; };
	if (std::adjacent_find(hits.begin(), hits.end(), sameID) != hits.end()) {
		// IDs can coincide, for example before deployment. Replay traversal
		// order to preserve all three insertion policies and the hit count.
		std::sort(hits.begin(), hits.end(), [](const RadiusHit& a, const RadiusHit& b) { return a.order < b.order; });
		for (const auto& hit : hits)
			insert(hit.entry);
	} else {
		// We know the exact number of results. Reuse caller capacity
		// where possible and avoid growing a managed vector repeatedly.
		if (objects.capacity() < static_cast<int>(hits.size()))
			objects.removeAll(static_cast<int>(hits.size()), 0);
		for (const auto& hit : hits)
			objects.emplace(hit.entry);
	}

	return static_cast<int>(hits.size());
}

} // namespace zone
} // namespace server

#endif

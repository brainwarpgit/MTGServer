#ifndef SHIPVISIBILITYRANGE_H_
#define SHIPVISIBILITYRANGE_H_

#include "server/zone/ZoneServer.h"
#include "server/zone/objects/creature/CreatureObject.h"

namespace server {
namespace zone {

inline float shipVisibilityRange(CreatureObject* pilot, uint64 objectID) {
	if (pilot != nullptr && pilot->isMissionRangeObject(objectID))
		return ZoneServer::SPACESTATIONRANGE;

	return ZoneServer::SPACECLOSEOBJECTRANGE;
}

}
}

#endif

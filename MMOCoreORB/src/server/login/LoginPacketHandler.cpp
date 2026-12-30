/*
				Copyright <SWGEmu>
		See file COPYING for copying conditions.*/


#include "objects.h"

#include "LoginPacketHandler.h"
#include "server/login/LoginServer.h"
#include "LoginProcessServerImplementation.h"

#include "account/AccountManager.h"

LoginPacketHandler::LoginPacketHandler(const String& s, LoginProcessServerImplementation* serv)
		: Logger(s) {

	processServer = serv;

	server = processServer->getLoginServer().get();

	setGlobalLogging(true);
	setLogging(false);
}

void LoginPacketHandler::handleMessage(Message* pack) {
	Reference<LoginClient*> client = server->getLoginClient(pack->getClient());

	if (client == nullptr)
		return;

	debug() << "parsing " << *pack;

	uint16 opcount = pack->parseShort();
	uint32 opcode = pack->parseInt();

	switch (opcount) {
	case 1:
		break;
	case 2:
		break;
	case 3:
		switch (opcode) {
			case 0xE87AD031:
			handleDeleteCharacterMessage(client, pack);
			break;
		}
		break;
	case 4:
		switch (opcode) {
		case 0x41131F96: //LoginClientID CLIENT VERSION BUILD DATE AND LOGIN INFO
			handleLoginClientID(client, pack);
			break;
		}
		break;
	case 5:
		break;
	default:
		break;
	}
}

void LoginPacketHandler::handleLoginClientID(LoginClient* client, Message* pack) {
	AccountManager* accountManager = server->getAccountManager();
	accountManager->loginAccount(client, pack);
}

void LoginPacketHandler::handleDeleteCharacterMessage(LoginClient* client, Message* pack) {
	if (!client->hasAccount()) {
		auto* msg = new DeleteCharacterReplyMessage(1); //FAIL
		client->sendMessage(msg);
		return;
	}

	uint32 accountId = client->getAccountID();

	uint32 ServerId = pack->parseInt();

	//pack->shiftOffset(4);
	uint64 charId = pack->parseLong();

	int dbDelete = 0;

#ifndef WITH_SWGREALMS_API
	// New characters are visible in the login list before the next zone save.
	// During that save both tables can contain the same character.
	StringBuffer key;
	key << "character_oid = " << charId << " AND account_id = " << accountId << " AND galaxy_id = " << ServerId;

	constexpr auto columns = "character_oid, account_id, galaxy_id, firstname, surname, race, gender, template, creation_date";
	StringBuffer archive;
	archive << "INSERT INTO deleted_characters (" << columns << ", db_deleted)"
			<< " SELECT " << columns << ", 0 FROM characters WHERE " << key
			<< " UNION ALL SELECT " << columns << ", 0 FROM characters_dirty WHERE " << key
			<< " LIMIT 1 ON DUPLICATE KEY UPDATE db_deleted = deleted_characters.db_deleted";

	// MyISAM cannot roll back a failed move. Only remove rows that match the
	// pending archive entry, and allow a retry without reopening a finished purge.
	StringBuffer sources;
	sources << " FROM deleted_characters a"
			<< " LEFT JOIN characters c USING (character_oid, account_id, galaxy_id)"
			<< " LEFT JOIN characters_dirty d USING (character_oid, account_id, galaxy_id)"
			<< " WHERE " << key;

	StringBuffer remove;
	remove << "DELETE c, d" << sources << " AND a.db_deleted = 0";

	StringBuffer verify;
	verify << "SELECT 1" << sources << " AND c.character_oid IS NULL AND d.character_oid IS NULL";

	try {
		auto* db = ServerDatabase::instance();
		UniqueReference<ResultSet*> archived(db->executeQuery(archive));
		UniqueReference<ResultSet*> removed(db->executeQuery(remove));
		UniqueReference<ResultSet*> result(db->executeQuery(verify));

		if (result == nullptr || !result->next()) {
			dbDelete = 1;
			error() << "Could not verify character deletion. " << endl << "QUERY: " << verify;
		}
	} catch (const Exception& e) {
		dbDelete = 1;
		error() << e.getMessage();
	}
#else // WITH_SWGREALMS_API
	auto swgRealmsAPI = SWGRealmsAPI::instance();
	String errorMessage;

	if (swgRealmsAPI == nullptr || !swgRealmsAPI->deleteCharacterBlocking(charId, accountId, ServerId, errorMessage)) {
		error() << "Failed to delete character: " << errorMessage;
		dbDelete = 1;
	}
#endif // WITH_SWGREALMS_API

	auto* msg = new DeleteCharacterReplyMessage(dbDelete);
	client->sendMessage(msg);
}



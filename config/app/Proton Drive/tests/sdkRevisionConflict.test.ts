import { describe, expect, test } from 'bun:test';

import { APICodeError } from '@protontech/drive-sdk/internal/apiService/errors';
import { REVISION_NO_LONGER_UP_TO_DATE, UploadManager } from '@protontech/drive-sdk/internal/upload/manager';

// The local patch of the SDK's upload manager (vendor/sdk/UPSTREAM): a new revision refused as built on an outdated one
// marks the cached node stale, so the next look at the file asks Proton Drive instead of sending that revision again

const NODE_UID = 'volume~node';
const ACTIVE_REVISION_UID = 'volume~node~revision';

const noLogs = { debug() {}, info() {}, warn() {}, error() {} };
const telemetry = { getLogger: () => noLogs, recordMetric() {} };

function managerWith(failure: Error) {
    const changed: string[] = [];
    const fail = async () => {
        throw failure;
    };
    const nodesService = {
        getNode: async () => ({ uid: NODE_UID, parentUid: 'volume~parent', activeRevision: { uid: ACTIVE_REVISION_UID } }),
        getNodeKeys: async () => ({ key: {}, contentKeyPacketSessionKey: {}, contentKeyPacket: new Uint8Array() }),
        notifyNodeChanged: async (uid: string) => {
            changed.push(uid);
        },
    };
    const cryptoService = { getSigningKeysForExistingNode: async () => ({ email: 'someone@example.com' }) };
    const apiService = { createDraftRevision: fail, uploadSmallRevision: fail };
    const manager = new UploadManager(
        telemetry as never,
        apiService as never,
        cryptoService as never,
        nodesService as never,
        undefined,
    );
    return { manager, changed };
}

const metadata = { mediaType: 'text/plain', expectedSize: 3 } as never;
const commitPayload = { armoredManifestSignature: '', armoredExtendedAttributes: '' };
const signingKeys = { signingKeys: { email: 'someone@example.com' } } as never;

describe("the SDK's upload manager, given an outdated revision", () => {
    const outdated = () => new APICodeError('Current revision is no longer up to date.', REVISION_NO_LONGER_UP_TO_DATE);

    test('a large upload marks the cached node stale, and fails as before', async () => {
        const { manager, changed } = managerWith(outdated());
        await expect(manager.createDraftRevision(NODE_UID, metadata)).rejects.toThrow('no longer up to date');
        expect(changed).toEqual([NODE_UID]);
    });

    test('a small upload marks the cached node stale, and fails as before', async () => {
        const { manager, changed } = managerWith(outdated());
        await expect(
            manager.uploadSmallRevision(NODE_UID, signingKeys, metadata, commitPayload, undefined, [], undefined),
        ).rejects.toThrow('no longer up to date');
        expect(changed).toEqual([NODE_UID]);
    });

    test('any other refusal leaves the cached node alone', async () => {
        const { manager, changed } = managerWith(new APICodeError('Something else', 2001));
        await expect(manager.createDraftRevision(NODE_UID, metadata)).rejects.toThrow('Something else');
        await expect(
            manager.uploadSmallRevision(NODE_UID, signingKeys, metadata, commitPayload, undefined, [], undefined),
        ).rejects.toThrow('Something else');
        expect(changed).toEqual([]);
    });
});

import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

import { type NodeEntity, NodeType, NodeWithSameNameExistsValidationError, type ProtonDriveClient } from '@protontech/drive-sdk';
import { ValidationError } from '@protontech/drive-sdk/errors';
import { ErrorCode } from '@protontech/drive-sdk/internal/apiService/errorCodes';
import { APICodeError } from '@protontech/drive-sdk/internal/apiService/errors';
import { REVISION_NO_LONGER_UP_TO_DATE, UploadManager } from '@protontech/drive-sdk/internal/upload/manager';

import { uploadLocalFileToDrive } from '../src/sdk/fileOps';
import { makeMockNode } from './helpers/mockNodes';

// A fix backported from the SDK's upstream main (vendor/sdk/UPSTREAM): an upload interrupted here leaves a draft
// revision on the file; the next upload of a new revision deletes that draft, when this client left it, and tries again

const CLIENT_UID = 'x86_64_setup-this-machine';
const OTHER_CLIENT_UID = 'someone-else';
const NODE_UID = 'volume~file';

const noLogs = { debug() {}, info() {}, warn() {}, error() {} };
const telemetry = { getLogger: () => noLogs, recordMetric() {} };

function draftRevisionConflict(draftClientUid: string) {
    return new ValidationError('Draft revision already exists', ErrorCode.ALREADY_EXISTS, {
        ConflictLinkID: 'file',
        ConflictRevisionID: null,
        ConflictDraftRevisionID: 'leftoverDraft',
        ConflictDraftClientUID: draftClientUid,
    });
}

function nameConflict(draftClientUid: string) {
    return new ValidationError('File already exists', ErrorCode.ALREADY_EXISTS, {
        ConflictLinkID: 'existing',
        ConflictRevisionID: 'activeRevision',
        ConflictDraftRevisionID: 'leftoverDraft',
        ConflictDraftClientUID: draftClientUid,
    });
}

/** An upload manager whose requests answer with `answers` in turn (an Error is thrown), recording what it asked. */
function managerAnswering(answers: { createDraftRevision?: unknown[]; uploadSmallRevision?: unknown[]; createDraft?: unknown[] }, deleteFails = false) {
    const asked: string[] = [];
    const changed: string[] = [];
    const answer = (name: keyof typeof answers) => async () => {
        asked.push(name);
        const next = answers[name]?.shift();
        if (next instanceof Error) {
            throw next;
        }
        return next;
    };
    const apiService = {
        createDraftRevision: answer('createDraftRevision'),
        uploadSmallRevision: answer('uploadSmallRevision'),
        createDraft: answer('createDraft'),
        deleteDraft: async (uid: string) => {
            asked.push(`deleteDraft ${uid}`);
        },
        deleteDraftRevision: async (uid: string) => {
            asked.push(`deleteDraftRevision ${uid}`);
            if (deleteFails) {
                throw new Error('Failed to delete');
            }
        },
    };
    const nodesService = {
        getNode: async () => ({ uid: NODE_UID, parentUid: 'volume~parent', activeRevision: { uid: `${NODE_UID}~active` } }),
        getNodeKeys: async () => ({ key: {}, hashKey: new Uint8Array(), contentKeyPacketSessionKey: {}, contentKeyPacket: new Uint8Array() }),
        notifyNodeChanged: async (uid: string) => {
            changed.push(uid);
        },
    };
    const cryptoService = {
        getSigningKeysForExistingNode: async () => ({ email: 'someone@example.com' }),
        generateFileCrypto: async () => ({
            nodeKeys: { encrypted: { armoredKey: '', armoredPassphrase: '', armoredPassphraseSignature: '' }, decrypted: {} },
            contentKey: { encrypted: { base64ContentKeyPacket: '', armoredContentKeyPacketSignature: '' }, decrypted: {} },
            encryptedNode: { encryptedName: '', hash: '' },
            signingKeys: { email: 'someone@example.com', addressId: 'address', nameAndPassphraseSigningKey: {} },
        }),
        getSigningKeysForNewNode: async () => ({ email: 'someone@example.com' }),
    };
    const manager = new UploadManager(
        telemetry as never,
        apiService as never,
        cryptoService as never,
        nodesService as never,
        CLIENT_UID,
    );
    return { manager, asked, changed };
}

const newRevision = { nodeRevisionUid: `${NODE_UID}~new` };
const commitPayload = { armoredManifestSignature: '', armoredExtendedAttributes: '' };
const signingKeys = { signingKeys: { email: 'someone@example.com' } } as never;
const metadata = (extra = {}) => ({ mediaType: 'text/plain', expectedSize: 3, ...extra }) as never;

describe("the SDK's upload manager, given a leftover draft revision on the file", () => {
    test('a large upload deletes the draft this client left, and tries again', async () => {
        const { manager, asked } = managerAnswering({ createDraftRevision: [draftRevisionConflict(CLIENT_UID), newRevision] });
        const draft = await manager.createDraftRevision(NODE_UID, metadata());
        expect(draft.nodeRevisionUid).toBe(`${NODE_UID}~new`);
        expect(asked).toEqual(['createDraftRevision', `deleteDraftRevision ${NODE_UID}~leftoverDraft`, 'createDraftRevision']);
    });

    test('a small upload deletes the draft this client left, and tries again', async () => {
        const { manager, asked } = managerAnswering({
            uploadSmallRevision: [draftRevisionConflict(CLIENT_UID), { nodeUid: NODE_UID, nodeRevisionUid: `${NODE_UID}~new` }],
        });
        const result = await manager.uploadSmallRevision(NODE_UID, signingKeys, metadata(), commitPayload, undefined, []);
        expect(result.nodeRevisionUid).toBe(`${NODE_UID}~new`);
        expect(asked).toEqual(['uploadSmallRevision', `deleteDraftRevision ${NODE_UID}~leftoverDraft`, 'uploadSmallRevision']);
    });

    test('the try after the draft is deleted still marks the cached node stale when its revision is outdated', async () => {
        const outdated = new APICodeError('Current revision is no longer up to date.', REVISION_NO_LONGER_UP_TO_DATE);
        const { manager, asked, changed } = managerAnswering({ createDraftRevision: [draftRevisionConflict(CLIENT_UID), outdated] });
        await expect(manager.createDraftRevision(NODE_UID, metadata())).rejects.toThrow('no longer up to date');
        expect(asked).toEqual(['createDraftRevision', `deleteDraftRevision ${NODE_UID}~leftoverDraft`, 'createDraftRevision']);
        expect(changed).toEqual([NODE_UID]);
    });

    test("another client's draft is left alone: the upload fails as an unfinished upload of that file", async () => {
        const { manager, asked } = managerAnswering({ createDraftRevision: [draftRevisionConflict(OTHER_CLIENT_UID)] });
        await expect(manager.createDraftRevision(NODE_UID, metadata())).rejects.toMatchObject({
            name: 'NodeWithSameNameExistsValidationError',
            existingNodeUid: NODE_UID,
            isUnfinishedUpload: true,
        });
        expect(asked).toEqual(['createDraftRevision']);
    });

    test('a draft that cannot be deleted fails the upload, without another try', async () => {
        const { manager, asked } = managerAnswering({ createDraftRevision: [draftRevisionConflict(CLIENT_UID)] }, true);
        await expect(manager.createDraftRevision(NODE_UID, metadata())).rejects.toMatchObject({
            message: 'Draft revision already exists',
            isUnfinishedUpload: true,
        });
        expect(asked).toEqual(['createDraftRevision', `deleteDraftRevision ${NODE_UID}~leftoverDraft`]);
    });

    test('a new file named like one with a leftover draft revision: only the draft revision goes, never the file', async () => {
        const { manager, asked } = managerAnswering({ createDraft: [nameConflict(CLIENT_UID)] });
        await expect(manager.createDraftNode('volume~parent', 'name', metadata())).rejects.toMatchObject({
            name: 'NodeWithSameNameExistsValidationError',
            existingNodeUid: 'volume~existing',
            isUnfinishedUpload: false,
        });
        expect(asked).toEqual(['createDraft', 'deleteDraftRevision volume~existing~leftoverDraft']);
    });

    test("a new file named like one with another client's draft revision: nothing is deleted", async () => {
        const { manager, asked } = managerAnswering({ createDraft: [nameConflict(OTHER_CLIENT_UID)] });
        await expect(manager.createDraftNode('volume~parent', 'name', metadata())).rejects.toMatchObject({
            existingNodeUid: 'volume~existing',
            isUnfinishedUpload: true,
        });
        expect(asked).toEqual(['createDraft']);
    });
});

const cleanups: Array<() => void> = [];
afterEach(() => {
    while (cleanups.length) cleanups.pop()!();
});

describe("uploadLocalFileToDrive, when another client's draft revision is in the way", () => {
    test('a new revision refused for it fails, instead of being tried again for ever', async () => {
        const dir = mkdtempSync(path.join(os.tmpdir(), 'pd-leftover-draft-'));
        cleanups.push(() => rmSync(dir, { recursive: true, force: true }));
        const localPath = path.join(dir, 'a.txt');
        writeFileSync(localPath, 'local content');
        const existing = makeMockNode({ uid: NODE_UID, parentUid: 'volume~root', nameStr: 'a.txt', type: NodeType.File, content: 'other' }) as NodeEntity;

        let revisionUploads = 0;
        const sdk = {
            getNode: async () => existing,
            getFileRevisionUploader: async () => ({
                uploadFromStream: async () => ({
                    completion: async () => {
                        revisionUploads++;
                        if (revisionUploads > 3) {
                            throw new Error('tried again for ever');
                        }
                        throw new NodeWithSameNameExistsValidationError('Draft revision already exists', 2500, NODE_UID, true);
                    },
                }),
            }),
        } as unknown as ProtonDriveClient;

        await expect(
            uploadLocalFileToDrive({ sdk, logger: noLogs, parentNode: 'volume~root', localPath, existingNodeUid: NODE_UID }),
        ).rejects.toThrow('Draft revision already exists');
        expect(revisionUploads).toBe(1);
    });
});

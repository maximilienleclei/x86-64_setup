import { c } from 'ttag';

import { DriveCrypto } from '../../crypto';
import { ValidationError } from '../../errors';
import { NodeType, ProtonDriveAccount, ProtonDriveTelemetry, ThumbnailResult, ThumbnailType } from '../../interface';
import { DriveAPIService } from '../apiService';
import { transformRevisionResponse } from '../nodes/apiService';
import { makeNodeUidFromRevisionUid, splitNodeUid } from '../uids';
import { DownloadAPIService } from './apiService';
import { DownloadCryptoService } from './cryptoService';
import { FileDownloader } from './fileDownloader';
import { NodesService, RevisionsService, SharesService } from './interface';
import { DownloadQueue } from './queue';
import { DownloadTelemetry } from './telemetry';
import { ThumbnailDownloader } from './thumbnailDownloader';

export function initDownloadModule(
    telemetry: ProtonDriveTelemetry,
    apiService: DriveAPIService,
    driveCrypto: DriveCrypto,
    account: ProtonDriveAccount,
    sharesService: SharesService,
    nodesService: NodesService,
    revisionsService: RevisionsService,
    ignoreManifestVerification = false,
) {
    const queue = new DownloadQueue();
    const api = new DownloadAPIService(apiService);
    const cryptoService = new DownloadCryptoService(driveCrypto, account);
    const downloadTelemetry = new DownloadTelemetry(telemetry, sharesService);

    async function getFileDownloader(nodeUid: string, signal?: AbortSignal): Promise<FileDownloader> {
        await queue.waitForCapacity(signal);

        let node, nodeKey;
        try {
            node = await nodesService.getNode(nodeUid);
            nodeKey = await nodesService.getNodeKeys(nodeUid);

            if (node.type === NodeType.Folder) {
                throw new ValidationError(c('Error').t`Cannot download a folder`);
            }
            if (!nodeKey.contentKeyPacketSessionKey) {
                throw new ValidationError(c('Error').t`This file has missing crypto material`);
            }
            if (!node.activeRevision) {
                throw new ValidationError(c('Error').t`This file has no version available to download`);
            }
        } catch (error: unknown) {
            queue.releaseCapacity();
            void downloadTelemetry.downloadInitFailed(nodeUid, error);
            throw error;
        }

        const onFinish = () => queue.releaseCapacity();

        return new FileDownloader(
            downloadTelemetry,
            api,
            cryptoService,
            {
                key: nodeKey.key,
                contentKeyPacketSessionKey: nodeKey.contentKeyPacketSessionKey,
            },
            node.activeRevision,
            signal,
            onFinish,
            ignoreManifestVerification,
        );
    }

    async function getFileRevisionDownloader(nodeRevisionUid: string, signal?: AbortSignal): Promise<FileDownloader> {
        await queue.waitForCapacity(signal);

        const nodeUid = makeNodeUidFromRevisionUid(nodeRevisionUid);

        let node, nodeKey, revision, firstPage;
        try {
            node = await nodesService.getNode(nodeUid);
            nodeKey = await nodesService.getNodeKeys(nodeUid);
            // Local patch (not in upstream SDK): the revision and its first blocks in one request, where upstream asked
            // for the revision (revisionsService.getRevision) and then for its blocks (FileDownloader)
            firstPage = await api.getRevisionPage(nodeRevisionUid, signal);
            const { volumeId, nodeId } = splitNodeUid(nodeUid);
            revision = await revisionsService.decryptRevision(
                nodeRevisionUid,
                transformRevisionResponse(volumeId, nodeId, firstPage),
            );

            if (node.type === NodeType.Folder) {
                throw new ValidationError(c('Error').t`Cannot download a folder`);
            }
            if (!nodeKey.contentKeyPacketSessionKey) {
                throw new ValidationError(c('Error').t`This file has missing crypto material`);
            }
        } catch (error: unknown) {
            queue.releaseCapacity();
            void downloadTelemetry.downloadInitFailed(nodeUid, error);
            throw error;
        }

        const onFinish = () => queue.releaseCapacity();

        return new FileDownloader(
            downloadTelemetry,
            api,
            cryptoService,
            {
                key: nodeKey.key,
                contentKeyPacketSessionKey: nodeKey.contentKeyPacketSessionKey,
            },
            revision,
            signal,
            onFinish,
            ignoreManifestVerification,
            firstPage,
        );
    }

    async function* iterateThumbnails(
        nodeUids: string[],
        thumbnailType?: ThumbnailType,
        signal?: AbortSignal,
    ): AsyncGenerator<ThumbnailResult> {
        const thumbnailDownloader = new ThumbnailDownloader(telemetry, nodesService, api, cryptoService);
        yield* thumbnailDownloader.iterateThumbnails(nodeUids, thumbnailType, signal);
    }

    return {
        getFileDownloader,
        getFileRevisionDownloader,
        iterateThumbnails,
    };
}

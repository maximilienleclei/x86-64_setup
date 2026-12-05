import { DriveAPIService, drivePaths, ObserverStream } from '../apiService';
import { batch } from '../batch';
import { makeNodeThumbnailUid, splitNodeRevisionUid, splitNodeThumbnailUid } from '../uids';
import { readStreamToUint8Array } from '../upload/streamReader';
import { BlockMetadata } from './interface';

const BLOCKS_PAGE_SIZE = 20;
const MAX_THUMBNAIL_IDS_PER_REQUEST = 30;

type GetRevisionResponse =
    drivePaths['/drive/v2/volumes/{volumeID}/files/{linkID}/revisions/{revisionID}']['get']['responses']['200']['content']['application/json'];
// Local patch (not in upstream SDK): a revision as the API gives it, with a page of its blocks (getRevisionPage)
export type RevisionPage = GetRevisionResponse['Revision'];

type PostGetThumbnailsRequest = Extract<
    drivePaths['/drive/volumes/{volumeID}/thumbnails']['post']['requestBody'],
    { content: object }
>['content']['application/json'];
type PostGetThumbnailsResponse =
    drivePaths['/drive/volumes/{volumeID}/thumbnails']['post']['responses']['200']['content']['application/json'];

export class DownloadAPIService {
    constructor(private apiService: DriveAPIService) {
        this.apiService = apiService;
    }

    /**
     * Local patch (not in upstream SDK): a revision with its first page of blocks, in one request. A download asks for
     * this once (index.ts getFileRevisionDownloader), then decrypts the revision from it and lists the blocks from it
     * (iterateRevisionBlocks firstPage), where upstream asked for the revision and then for its blocks.
     */
    async getRevisionPage(nodeRevisionUid: string, signal?: AbortSignal, fromBlockIndex = 1): Promise<RevisionPage> {
        const { volumeId, nodeId, revisionId } = splitNodeRevisionUid(nodeRevisionUid);
        const result = await this.apiService.get<GetRevisionResponse>(
            `drive/v2/volumes/${volumeId}/files/${nodeId}/revisions/${revisionId}?PageSize=${BLOCKS_PAGE_SIZE}&FromBlockIndex=${fromBlockIndex}`,
            signal,
        );
        return result.Revision;
    }

    /**
     * Local patch (not in upstream SDK): `firstPage`, the page from block 1 already asked for (getRevisionPage), is used
     * instead of asking again; and a page of fewer than BLOCKS_PAGE_SIZE blocks is the last one, where upstream asked
     * for one more page to find it empty. That is two of the three requests a file of one block cost before it was
     * downloaded. A list of blocks cut short could never pass for the whole file: the manifest signature checked after
     * the download covers every block (fileDownloader.ts verifyManifest).
     */
    async *iterateRevisionBlocks(
        nodeRevisionUid: string,
        signal?: AbortSignal,
        fromBlockIndex = 1,
        firstPage?: RevisionPage,
    ): AsyncGenerator<
        | { type: 'manifestSignature'; armoredManifestSignature?: string }
        | { type: 'thumbnail'; base64sha256Hash: string }
        | ({ type: 'block' } & BlockMetadata)
    > {
        while (true) {
            if (signal?.aborted) {
                break;
            }

            const revision =
                firstPage && fromBlockIndex === 1
                    ? firstPage
                    : await this.getRevisionPage(nodeRevisionUid, signal, fromBlockIndex);
            firstPage = undefined;

            if (fromBlockIndex === 1) {
                yield {
                    type: 'manifestSignature',
                    armoredManifestSignature: revision.ManifestSignature || undefined,
                };

                if (revision.Thumbnails.length > 0) {
                    for (const block of revision.Thumbnails) {
                        yield {
                            type: 'thumbnail',
                            base64sha256Hash: block.Hash,
                        };
                    }
                }
            }

            if (revision.Blocks.length === 0) {
                break;
            }

            for (const block of revision.Blocks) {
                yield {
                    type: 'block',
                    ...transformBlock(block),
                };
                fromBlockIndex = block.Index + 1;
            }

            if (revision.Blocks.length < BLOCKS_PAGE_SIZE) {
                break;
            }
        }
    }

    async getRevisionBlockToken(
        nodeRevisionUid: string,
        blockIndex: number,
        signal?: AbortSignal,
    ): Promise<BlockMetadata> {
        const { volumeId, nodeId, revisionId } = splitNodeRevisionUid(nodeRevisionUid);

        const result = await this.apiService.get<GetRevisionResponse>(
            `drive/v2/volumes/${volumeId}/files/${nodeId}/revisions/${revisionId}?PageSize=1&FromBlockIndex=${blockIndex}`,
            signal,
        );

        const block = result.Revision.Blocks[0];
        return transformBlock(block);
    }

    async downloadBlock(
        baseUrl: string,
        token: string,
        onProgress?: (downloadedBytes: number) => void,
        signal?: AbortSignal,
    ): Promise<Uint8Array<ArrayBuffer>> {
        const rawBlockStream = await this.apiService.getBlockStream(baseUrl, token, signal);
        const progressStream = new ObserverStream((value) => {
            onProgress?.(value.length);
        });
        const blockStream = rawBlockStream.pipeThrough(progressStream);
        const encryptedBlock = readStreamToUint8Array(blockStream);
        return encryptedBlock;
    }

    async *iterateThumbnails(
        thumbnailUids: string[],
        signal?: AbortSignal,
    ): AsyncGenerator<
        { uid: string; ok: true; bareUrl: string; token: string } | { uid: string; ok: false; error: string }
    > {
        const splitedThumbnailsIds = thumbnailUids.map(splitNodeThumbnailUid);

        const thumbnailIdsByVolumeId = new Map<string, { volumeId: string; thumbnailId: string; nodeId: string }[]>();
        for (const { volumeId, thumbnailId, nodeId } of splitedThumbnailsIds) {
            if (!thumbnailIdsByVolumeId.has(volumeId)) {
                thumbnailIdsByVolumeId.set(volumeId, []);
            }
            thumbnailIdsByVolumeId.get(volumeId)?.push({ volumeId, thumbnailId, nodeId });
        }

        for (const [volumeId, thumbnailIds] of thumbnailIdsByVolumeId.entries()) {
            for (const thumbnailIdBatch of batch(thumbnailIds, MAX_THUMBNAIL_IDS_PER_REQUEST)) {
                const result = await this.apiService.post<PostGetThumbnailsRequest, PostGetThumbnailsResponse>(
                    `drive/volumes/${volumeId}/thumbnails`,
                    {
                        ThumbnailIDs: thumbnailIdBatch.map(({ thumbnailId }) => thumbnailId),
                    },
                    signal,
                );

                for (const thumbnail of result.Thumbnails) {
                    const id = thumbnailIdBatch.find(({ thumbnailId }) => thumbnailId === thumbnail.ThumbnailID);
                    if (!id) {
                        continue;
                    }
                    yield {
                        uid: makeNodeThumbnailUid(id.volumeId, id.nodeId, thumbnail.ThumbnailID),
                        ok: true,
                        bareUrl: thumbnail.BareURL,
                        token: thumbnail.Token,
                    };
                }

                for (const error of result.Errors) {
                    const id = thumbnailIdBatch.find(({ thumbnailId }) => thumbnailId === error.ThumbnailID);
                    if (!id) {
                        continue;
                    }
                    yield {
                        uid: makeNodeThumbnailUid(id.volumeId, id.nodeId, error.ThumbnailID),
                        ok: false,
                        error: error.Error,
                    };
                }
            }
        }
    }
}

function transformBlock(block: GetRevisionResponse['Revision']['Blocks'][0]): BlockMetadata {
    return {
        index: block.Index,
        bareUrl: block.BareURL as string,
        token: block.Token as string,
        base64sha256Hash: block.Hash,
        signatureEmail: block.SignatureEmail || undefined,
    };
}

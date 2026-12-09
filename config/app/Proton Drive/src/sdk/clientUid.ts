import { mkdir } from 'node:fs/promises';
import { join } from 'node:path';

import type { Logger } from '@protontech/drive-sdk/interface/telemetry';

import type { Config } from './config';
import { LEGACY_CLIENT_UID_PREFIXES } from './fileOps';

const CLIENT_UID_FILE = 'clientUid.json';

interface ClientUidFile {
    clientUid: string;
}

/**
 * Returns a persistent client UID for this machine and CLI variant (`prefix`)
 * stored as plain JSON in cache directory.
 */
export async function getOrGenerateClientUid(config: Config, logger: Logger): Promise<string> {
    const path = join(config.appDir, CLIENT_UID_FILE);
    const file = Bun.file(path);

    if (await file.exists()) {
        try {
            const data = JSON.parse(await file.text()) as ClientUidFile;
            if (typeof data.clientUid === 'string' && acceptedUidPrefixes(config.clientUidPrefix).some((p) => data.clientUid.startsWith(p))) {
                logger.debug(`Using client UID: ${data.clientUid}`);
                return data.clientUid;
            }
        } catch (error: unknown) {
            logger.error(`Failed to load client UID`, error);
        }
    }

    const clientUid = `${config.clientUidPrefix}-${crypto.randomUUID()}`;
    await mkdir(config.appDir, { recursive: true });
    const payload: ClientUidFile = { clientUid };
    await Bun.write(path, `${JSON.stringify(payload, null, 2)}\n`);

    logger.info(`Generated new client UID: ${clientUid}`);
    return clientUid;
}

// A UID made under this prefix, or under upstream's (a machine set up before the rename keeps its own)
function acceptedUidPrefixes(prefix: string): string[] {
    return [prefix, ...LEGACY_CLIENT_UID_PREFIXES].map((p) => `${p}-`);
}

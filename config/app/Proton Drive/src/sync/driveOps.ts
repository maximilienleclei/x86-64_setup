// How an operation the control socket asks for fails, with the errno that says why: ENOENT for a path that isn't there,
// EEXIST for a target in the way, EINVAL for something that can't be done to that item (putting back Proton Drive's
// version of a file it has none of), EIO for anything else (busy moving files, another account's records, say).
export type DriveOpErrorCode = 'ENOENT' | 'EEXIST' | 'EINVAL' | 'EIO';

export class DriveOpError extends Error {
    constructor(
        readonly code: DriveOpErrorCode,
        message: string,
        options?: { cause?: unknown },
    ) {
        super(message, options);
        this.name = 'DriveOpError';
    }
}

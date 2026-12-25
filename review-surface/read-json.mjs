// Reads and atomically writes JSON data files. A missing or unparseable file is an explicit error
// (`DataFileError`, carrying the HTTP status the API answers with): 404 when the
// data build has not written it, 500 when it is corrupt. Never empty data.
import fs from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';

export class DataFileError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export function readJson(filePath) {
  let text;
  try {
    text = fs.readFileSync(filePath, 'utf8');
  } catch (error) {
    if (error.code === 'ENOENT') {
      throw new DataFileError(404, `data file not found: ${filePath}; run the review data build first`);
    }
    throw new DataFileError(500, `cannot read data file ${filePath}: ${error.message}`);
  }
  try {
    return JSON.parse(text);
  } catch (error) {
    throw new DataFileError(500, `data file ${filePath} is not valid JSON: ${error.message}`);
  }
}

// User-written state (annotations, labels) legitimately does not exist until the
// first write; only then is "absent" the empty list. A corrupt file is still an error.
export function readUserState(filePath) {
  return fs.existsSync(filePath) ? readJson(filePath) : [];
}

// Atomically persists JSON via temp file + rename so crashes never truncate the file.
export async function writeJsonAtomic(filePath, value) {
  const dir = path.dirname(filePath);
  await fs.promises.mkdir(dir, { recursive: true });
  const tmpPath = path.join(dir, `.${path.basename(filePath)}.${process.pid}.${randomUUID()}.tmp`);
  try {
    await fs.promises.writeFile(tmpPath, JSON.stringify(value, null, 2), 'utf8');
    await fs.promises.rename(tmpPath, filePath);
  } catch (error) {
    await fs.promises.rm(tmpPath, { force: true }).catch(() => {});
    throw error;
  }
}

// Serializes read-modify-write mutations per user-state file with atomic writes.
export function createUserStateStore(filePath) {
  let pending = Promise.resolve();
  return {
    read: () => readUserState(filePath),
    update: (mutator) => {
      const run = pending.then(async () => {
        const current = readUserState(filePath);
        const { next, result } = await mutator(current);
        await writeJsonAtomic(filePath, next);
        return result;
      });
      pending = run.catch(() => {});
      return run;
    },
  };
}

// A run-scoped file that is absent means "no such run" (null); a corrupt one still throws.
export function readRunJson(filePath) {
  try {
    return readJson(filePath);
  } catch (error) {
    if (error instanceof DataFileError && error.status === 404) return null;
    throw error;
  }
}

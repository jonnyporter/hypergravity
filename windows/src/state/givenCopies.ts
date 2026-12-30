/** Copies of the documents of drafts and waiting messages. They outlast the app, and whatever happens to the files meanwhile. */
const NAME = "hypergravity.given.v1";
const STORE = "copies";
/** Longer than a draft lies around somewhere. */
const KEPT = 60 * 86_400_000;

interface Copy {
  id: string;
  at: number;
  file?: Blob;
  /** What the helper calls it, so that a new start of the app goes on with what has arrived. */
  ticket?: string;
}

const done = <T>(request: IDBRequest<T>): Promise<T> =>
  new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });

let opening: Promise<IDBDatabase> | null = null;
function open(): Promise<IDBDatabase> {
  opening ??= (async () => {
    const request = indexedDB.open(NAME, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: "id" }).createIndex("at", "at");
    const base = await done(request);
    const old = base.transaction(STORE, "readwrite").objectStore(STORE).index("at").openCursor(IDBKeyRange.upperBound(Date.now() - KEPT));
    old.onsuccess = () => {
      old.result?.delete();
      old.result?.continue();
    };
    return base;
  })();
  opening.catch(() => (opening = null));
  return opening;
}

const store = async (mode: IDBTransactionMode): Promise<IDBObjectStore> => (await open()).transaction(STORE, mode).objectStore(STORE);

export const copyOf = async (id: string): Promise<Partial<Copy>> => ((await done((await store("readonly")).get(id))) as Copy | undefined) ?? {};

export async function putCopy(id: string, change: Pick<Copy, "file" | "ticket">): Promise<void> {
  const copies = await store("readwrite");
  const before = (await done(copies.get(id))) as Copy | undefined;
  await done(copies.put({ ...before, ...change, id, at: Date.now() } satisfies Copy));
}

export const dropCopy = async (id: string): Promise<unknown> => done((await store("readwrite")).delete(id));

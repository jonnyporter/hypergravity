// Reads the synthetic data of the Mac picture book and the route table of the native shell,
// so the development gallery draws exactly the data that the reference pictures show.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const read = (path) => readFileSync(join(here, "..", "..", path), "utf8").replace(/\r\n/g, "\n");

const snake = (name) => name.replace(/([a-z0-9])([A-Z])/g, "$1_$2").toLowerCase();

/** `operation` to `{method, path}`, where `{field}` in a path is a field of the request. */
export function readRoutes() {
  const text = read("windows/src-tauri/src/supervisor.rs");
  const from = text.indexOf("fn resolve_api_call(");
  const body = text.slice(from, text.indexOf("\n}\n", from));
  const routes = {};
  const starts = [...body.matchAll(/^ {8}ApiCall::(\w+)/gm)];
  starts.forEach((start, index) => {
    const block = body.slice(start.index, starts[index + 1]?.index ?? body.length);
    const method = block.match(/Method::(\w+)/)?.[1] ?? "GET";
    const path = [...block.matchAll(/"(\/[^"]*)"/g)].map((found) => found[1])[0] ?? "/";
    const bound = Object.fromEntries(
      [...block.matchAll(/let (\w+) = \w+\(&?(\w+)/g)].map((found) => [found[1], found[2]])
    );
    routes[snake(start[1])] = {
      method,
      path: path.replace(/\{(\w+)\}/g, (_, name) => `{${bound[name] ?? name}}`),
    };
  });
  return routes;
}

function unindent(text) {
  const lines = text.split("\n");
  const depth = lines.at(-1).length;
  return lines.slice(0, -1).map((line) => line.slice(depth)).join("\n");
}

function parse(json) {
  try {
    return JSON.parse(json);
  } catch {
    return undefined;
  }
}

/** `"GET /api/..."` to the answer that the Mac picture book gives. */
export function readAnswers() {
  const text = read("mac/Tests/ParityBookTests.swift");
  const from = text.indexOf("static func respond(to request");
  const body = text.slice(from);
  const answers = {};
  const starts = [...body.matchAll(/^ {8}case (\("[^\n]*\)):$/gm)];
  starts.forEach((start, index) => {
    const block = body.slice(start.index, starts[index + 1]?.index ?? body.length);
    const long = [...block.matchAll(/ok\("""\n([\s\S]*?\n[ ]*)"""\)/g)].at(-1);
    const short = [...block.matchAll(/ok\(#"(.*?)"#\)/g)].at(-1);
    let value;
    if (long) {
      const plain = unindent(long[1]).replace(/\\(["\\nt])/g, (_, mark) =>
        mark === "n" ? "\n" : mark === "t" ? "\t" : mark
      );
      value = parse(plain);
    } else if (short) {
      value = parse(short[1]);
    }
    for (const key of start[1].matchAll(/\("(\w+)", "([^"]+)"\)/g)) {
      answers[`${key[1]} ${key[2]}`] = value ?? null;
    }
  });
  for (const [name, key] of [["activeComputerStateJSON", "computerActive"]]) {
    const found = text.match(new RegExp(`static let ${name} = """\\n([\\s\\S]*?\\n[ ]*)"""`));
    if (found) answers[key] = parse(unindent(found[1]));
  }
  const status = [...text.slice(text.indexOf("static func serverStatus")).matchAll(/json = """\n([\s\S]*?\n[ ]*)"""/g)];
  answers.statusPC = parse(unindent(status[0][1]));
  answers.statusMac = parse(unindent(status[1][1]));
  return answers;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const routes = readRoutes();
  const answers = readAnswers();
  console.log(Object.keys(routes).length, "operations");
  for (const [key, value] of Object.entries(answers)) {
    console.log(value ? "ok     " : "missing", key);
  }
}

//! Finds what a project offers to check itself with: tests, types, lint and builds, also in folders further down.

use super::spec;
use crate::files;
use crate::path;
use crate::runner::tools;
use crate::store::GateSpec;
use regex::Regex;
use serde_json::{Map, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::LazyLock;

const DEEPEST: usize = 3;
const MOST_FOLDERS: usize = 2000;
pub const MOST: usize = 24;
const SKIPPED: [&str; 15] = [
    "node_modules", "vendor", "target", "build", "dist", "out", "Pods", "Carthage", "DerivedData", "venv", "coverage", "fixtures", "testdata",
    "third_party", "bower_components",
];
const MANIFESTS: [&str; 23] = [
    "package.json", "pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini", "requirements.txt", "manage.py", "Cargo.toml", "go.mod",
    "Makefile", "makefile", "GNUmakefile", "Package.swift", "gradlew", "mvnw", "pom.xml", "mix.exs", "Gemfile", "composer.json", "deno.json", "deno.jsonc",
    "pubspec.yaml",
];
const USUAL: u32 = 900;
const LONG: u32 = 1800;

pub struct CheckFinder<'a> {
    pub root: &'a str,
    /// Where installed packages can be when the folder itself has none: the main folder of the repository.
    pub main_root: Option<String>,
    pub workspace: &'a str,
}

fn join(folder: &str, name: &str) -> String {
    if folder.is_empty() { name.to_string() } else { format!("{folder}/{name}") }
}

fn above(folder: &str) -> Option<&str> {
    (!folder.is_empty()).then(|| folder.rsplit_once('/').map_or("", |(above, _)| above))
}

/// Make and Swift come with the tools for a Mac. Elsewhere, few people have them.
fn is_usual(program: &str) -> bool {
    tools::find(program).is_some()
}

/// The programs of an environment of Python, below it.
const PROGRAMS: &str = if cfg!(windows) { "Scripts" } else { "bin" };

impl CheckFinder<'_> {
    /// Without `git check-ignore`, which the caller asks about the folders that were found.
    pub fn find(&self) -> Vec<GateSpec> {
        self.folders().iter().flat_map(|folder| self.checks(folder)).collect()
    }

    /// Folders with something in them that says how a project is built, the nearest first.
    fn folders(&self) -> Vec<String> {
        let (mut found, mut level, mut seen) = (Vec::new(), vec![String::new()], 0);
        for depth in 0..=DEEPEST {
            let mut next = Vec::new();
            for folder in level {
                seen += 1;
                if seen > MOST_FOLDERS {
                    continue;
                }
                let names = self.names(&folder);
                for name in names.iter().filter(|_| depth < DEEPEST) {
                    let below = join(&folder, name);
                    let is_wanted = !name.starts_with('.') && !SKIPPED.contains(&name.as_str()) && name != "__pycache__" && !name.contains(".xc");
                    // Another repository, or another copy of this one, stays out.
                    if is_wanted && files::is_folder(&self.path(&below)) && !self.path(&below).join(".git").exists() {
                        next.push(below);
                    }
                }
                if names.iter().any(|name| MANIFESTS.contains(&name.as_str()) || is_solution(name)) {
                    found.push(folder);
                }
            }
            level = next;
        }
        found
    }

    fn path(&self, name: &str) -> PathBuf {
        path::join(self.root, name)
    }

    fn names(&self, folder: &str) -> Vec<String> {
        let mut names: Vec<String> =
            fs::read_dir(self.path(folder)).into_iter().flatten().flatten().map(|entry| entry.file_name().to_string_lossy().into_owned()).collect();
        names.sort();
        names
    }

    fn has(&self, name: &str) -> bool {
        self.path(name).exists()
    }

    /// Installed packages: in the folder, or in the main folder, from where a check gets them.
    fn has_installed(&self, name: &str) -> bool {
        self.has(name) || self.main_root.as_ref().is_some_and(|main| path::join(main, name).exists())
    }

    fn text(&self, name: &str) -> String {
        let path = self.path(name);
        let is_small = path.metadata().is_ok_and(|info| info.is_file() && info.len() < 2_000_000);
        let content = if is_small { fs::read(path).unwrap_or_default() } else { Vec::new() };
        String::from_utf8_lossy(&content).trim_start_matches('\u{feff}').to_string()
    }

    fn json(&self, name: &str) -> Option<Map<String, Value>> {
        serde_json::from_str(&self.text(name)).ok()
    }

    /// The nearest folder from here up to the root for which something is true.
    fn nearest<T>(&self, folder: &str, look: impl Fn(&str) -> Option<T>) -> Option<T> {
        std::iter::successors(Some(folder), |folder| above(folder)).find_map(look)
    }

    fn check(&self, folder: &str, command: &str) -> GateSpec {
        self.named(folder, command, command, USUAL, "custom")
    }

    fn long(&self, folder: &str, command: &str) -> GateSpec {
        self.named(folder, command, command, LONG, "custom")
    }

    fn named(&self, folder: &str, command: &str, name: &str, timeout: u32, preset: &str) -> GateSpec {
        let mut words = command.split(' ').filter(|word| !word.is_empty()).map(str::to_string);
        let program = words.next().unwrap_or_default();
        let name = if folder.is_empty() { name.to_string() } else { format!("{name} ({folder})") };
        spec(self.workspace, name, program, words.collect(), folder, timeout, preset)
    }

    fn checks(&self, folder: &str) -> Vec<GateSpec> {
        [self.node(folder), self.python(folder), self.swift(folder), self.rust(folder), self.others(folder), self.make(folder)].concat()
    }

    fn node(&self, folder: &str) -> Vec<GateSpec> {
        let Some(manifest) = self.json(&join(folder, "package.json")) else { return vec![] };
        let empty = Map::new();
        let scripts = manifest.get("scripts").and_then(Value::as_object).unwrap_or(&empty);
        let script = |name: &str| scripts.get(name).and_then(Value::as_str);
        let locks = [
            ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun"), ("package-lock.json", "npm"),
            ("npm-shrinkwrap.json", "npm"),
        ];
        let program = self.nearest(folder, |place| {
            let manifest = self.json(&join(place, "package.json"));
            let named = manifest.as_ref().and_then(|manifest| manifest.get("packageManager")?.as_str()?.split('@').next());
            let known = named.and_then(|named| ["npm", "pnpm", "yarn", "bun"].into_iter().find(|known| *known == named));
            known.or_else(|| locks.iter().find(|(lock, _)| self.has(&join(place, lock))).map(|(_, program)| *program))
        });
        let program = program.unwrap_or("npm");

        let run = |script: &str, preset: &str| {
            let is_short = script == "test" && program != "bun";
            let command = if is_short { format!("{program} test") } else { format!("{program} run {script}") };
            self.named(folder, &command, &command, USUAL, preset)
        };
        let mut found = Vec::new();
        if script("test").is_some_and(|test| !test.contains("no test specified")) {
            found.push(run("test", "npmTest"));
        }
        let types = ["typecheck", "type-check", "types", "check-types", "check:types", "types:check", "tsc"].into_iter().find(|name| script(name).is_some());
        let settings = join(folder, "tsconfig.json");
        if let Some(types) = types {
            found.push(run(types, "custom"));
        } else if self.has(&settings)
            && !self.text(&settings).contains("\"references\"")
            && !script("build").is_some_and(|build| build.contains("tsc"))
            && self.has_installed(&join(folder, "node_modules/.bin/tsc"))
        {
            found.push(self.named(folder, "node_modules/.bin/tsc --noEmit", "tsc --noEmit", USUAL, "custom"));
        }
        found.extend(["lint", "check"].into_iter().filter(|name| script(name).is_some()).map(|name| run(name, "custom")));
        if script("build").is_some() {
            found.push(run("build", "npmBuild"));
        }
        found
    }

    fn python(&self, folder: &str) -> Vec<GateSpec> {
        let here = |name: &str| self.has(&join(folder, name));
        let manifests = ["pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini", "requirements.txt", "requirements-dev.txt", "manage.py"];
        if !manifests.iter().any(|name| here(name)) {
            return vec![];
        }
        let has_program = |environment: &str, program: &str| {
            let ending = if cfg!(windows) { ".exe" } else { "" };
            self.has_installed(&join(folder, &format!("{environment}/{PROGRAMS}/{program}{ending}")))
        };
        let project = self.text(&join(folder, "pyproject.toml"));
        let environment = [".venv", "venv"].into_iter().find(|name| has_program(name, "python"));
        let is_installed = |program: &str| environment.is_some_and(|environment| has_program(environment, program));
        let uses_uv = here("uv.lock");
        let python = environment.map_or_else(system_python, |environment| format!("{environment}/{PROGRAMS}/python"));
        let tests = ["tests", "test"].into_iter().find(|name| here(name));
        let has_tests = tests.is_some() || self.names(folder).iter().any(|name| name.starts_with("test_") && name.ends_with(".py"));

        let mut found = Vec::new();
        let mut add = |command: String, name: &str| found.push(self.named(folder, &command, name, USUAL, "custom"));
        let names_pytest = manifests.iter().any(|name| self.text(&join(folder, name)).contains("pytest"))
            || here("pytest.ini")
            || here("conftest.py")
            || tests.is_some_and(|tests| here(&format!("{tests}/conftest.py")));
        if has_tests && (is_installed("pytest") || names_pytest) {
            add(if uses_uv && !is_installed("pytest") { "uv run pytest".to_string() } else { format!("{python} -m pytest") }, "pytest");
        } else if here("manage.py") {
            add(format!("{python} manage.py test"), "manage.py test");
        } else if has_tests {
            add(format!("{python} -m unittest{}", tests.map_or(String::new(), |tests| format!(" discover -s {tests}"))), "unittest");
        }
        if (project.contains("[tool.mypy") || here("mypy.ini")) && is_installed("mypy") {
            add(format!("{python} -m mypy ."), "mypy");
        }
        if (project.contains("[tool.ruff") || here("ruff.toml") || here(".ruff.toml")) && is_installed("ruff") {
            add(format!("{python} -m ruff check"), "ruff check");
        }
        found
    }

    /// Only packages. A project of Xcode needs a Mac.
    fn swift(&self, folder: &str) -> Vec<GateSpec> {
        let package = self.text(&join(folder, "Package.swift"));
        if package.is_empty() || !is_usual("swift") {
            return vec![];
        }
        let command = if package.contains(".testTarget(") { "swift test" } else { "swift build" };
        vec![self.named(folder, command, command, LONG, "swiftTest")]
    }

    fn rust(&self, folder: &str) -> Vec<GateSpec> {
        let manifest = self.text(&join(folder, "Cargo.toml"));
        // A member is tested together with its workspace.
        let has_workspace = |place: &str| self.text(&join(place, "Cargo.toml")).contains("[workspace").then_some(());
        let is_member = above(folder).is_some_and(|above| self.nearest(above, has_workspace).is_some());
        if manifest.is_empty() || is_member {
            return vec![];
        }
        vec![self.long(folder, if manifest.contains("[workspace") { "cargo test --workspace" } else { "cargo test" })]
    }

    fn others(&self, folder: &str) -> Vec<GateSpec> {
        let here = |name: &str| self.has(&join(folder, name));
        let mut found = Vec::new();
        if here("go.mod") {
            found.push(self.check(folder, "go test ./..."));
        }
        if here(if cfg!(windows) { "gradlew.bat" } else { "gradlew" }) {
            found.push(self.long(folder, "./gradlew test"));
        }
        if here(if cfg!(windows) { "mvnw.cmd" } else { "mvnw" }) {
            found.push(self.long(folder, "./mvnw test"));
        } else if here("pom.xml") {
            found.push(self.long(folder, "mvn test"));
        }
        if here("mix.exs") {
            found.push(self.check(folder, "mix test"));
        }
        if here("Gemfile") {
            if here("spec") {
                found.push(self.check(folder, "bundle exec rspec"));
            } else if here("bin/rails") {
                found.push(self.check(folder, if cfg!(windows) { "ruby bin/rails test" } else { "bin/rails test" }));
            }
        }
        if here("composer.json") && self.has_installed(&join(folder, "vendor/bin/phpunit")) {
            found.push(self.named(folder, "vendor/bin/phpunit", "phpunit", USUAL, "custom"));
        }
        if here("deno.json") || here("deno.jsonc") {
            found.push(self.check(folder, "deno test"));
        }
        if here("pubspec.yaml") && here("test") {
            let is_flutter = self.text(&join(folder, "pubspec.yaml")).contains("sdk: flutter");
            found.push(self.check(folder, if is_flutter { "flutter test" } else { "dart test" }));
        }
        if self.names(folder).iter().any(|name| is_solution(name)) {
            found.push(self.long(folder, "dotnet test"));
        }
        found
    }

    fn make(&self, folder: &str) -> Vec<GateSpec> {
        static RULE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^([\w.-]+(?:\s+[\w.-]+)*)\s*::?(.*)$").expect("a pattern"));
        let Some(file) = ["GNUmakefile", "makefile", "Makefile"].into_iter().map(|name| join(folder, name)).find(|name| self.has(name)) else { return vec![] };
        if !is_usual("make") {
            return vec![];
        }
        let text = self.text(&file);
        // With an equals sign after it, it is a variable.
        let rules = text.lines().filter_map(|line| RULE.captures(line)).filter(|rule| !rule[2].starts_with('='));
        let targets: Vec<String> = rules.flat_map(|rule| rule[1].split_whitespace().map(str::to_string).collect::<Vec<_>>()).collect();
        ["test", "check", "lint"].into_iter().filter(|name| targets.iter().any(|target| target == name)).map(|name| self.check(folder, &format!("make {name}"))).collect()
    }
}

fn is_solution(name: &str) -> bool {
    Path::new(name).extension().is_some_and(|ending| ending == "sln" || ending == "slnx")
}

/// The name of the Python that is installed for everyone.
fn system_python() -> String {
    let names: &[&str] = if cfg!(windows) { &["python", "py"] } else { &["python3"] };
    names.iter().find(|name| tools::find(name).is_some()).unwrap_or(&names[0]).to_string()
}

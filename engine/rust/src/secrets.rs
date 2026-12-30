//! Files with keys in them. The same rules as `looks_secret` in `server/hypergravity_server/files/hiding.py`.

use std::path::Path;

const EXAMPLE_WORDS: [&str; 6] = ["example", "sample", "template", "dist", "defaults", "schema"];

pub fn looks_secret(path: &str) -> bool {
    let name = path.rsplit('/').next().unwrap_or(path).to_lowercase();
    let name = name.strip_suffix('\n').unwrap_or(&name);
    looks_like_variables(name) || looks_like_a_key(name)
}

fn looks_like_variables(name: &str) -> bool {
    let is_example = |text: &str| text.split('.').any(|part| EXAMPLE_WORDS.contains(&part));
    if name == ".env" || name == ".envrc" {
        return true;
    }
    if name.strip_prefix(".env.").is_some_and(|rest| !is_example(rest)) {
        return true;
    }
    name.len() > 4 && name.ends_with(".env") && !is_example(name)
}

fn looks_like_a_key(name: &str) -> bool {
    let ending = name.rsplit_once('.').map(|(_, ending)| ending);
    matches!(name, "id_rsa" | "id_dsa" | "id_ecdsa" | "id_ed25519" | ".netrc" | ".npmrc" | ".pypirc" | ".git-credentials" | "credentials" | "credentials.json")
        || matches!(ending, Some("pem" | "p12" | "pfx" | "key" | "keystore" | "jks" | "kdbx"))
        || matches!(name.split_once('.'), Some(("secret" | "secrets", "json" | "yaml" | "yml" | "toml")))
}

/// Whether there is such a file anywhere in a folder. `name` is where the folder is in its repository.
pub fn has_secret(folder: &Path, name: &str) -> bool {
    crate::files::any_below(folder, name, &mut looks_secret)
}

#[cfg(test)]
mod tests {
    use super::looks_secret;

    #[test]
    fn keys_are_known_by_their_names_and_examples_are_not() {
        for name in [
            ".env", "a/.env", ".ENV", ".env.local", ".env.", ".envrc", "prod.env", ".env.production.local", "deep/er/id_rsa", "cert.pem", ".pem", "x.key", ".npmrc",
            "credentials", "credentials.json", "secret.yaml", "secrets.toml", "a/Secrets.JSON", ".git-credentials", "store.kdbx",
        ] {
            assert!(looks_secret(name), "{name}");
        }
        for name in [
            ".env.example", ".env.local.sample", "example.env", ".env/readme.md", "env", "environment.ts", "id_rsa.pub", "keyboard.ts", "credentials.md", "secrets.py",
            "secret", ".env.dist.php", "my.template.env", "pem", ".envelope",
        ] {
            assert!(!looks_secret(name), "{name}");
        }
    }
}

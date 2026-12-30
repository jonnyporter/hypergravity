//! What is a password or the like. It never leaves the hands.

use std::collections::HashSet;

/// Some fields show what is in them and are still about a secret, as when somebody asked to see the password.
pub fn is_secret_name(name: &str) -> bool {
    // Some names are written as in a program: newPassword, apiKey.
    let (mut spaced, mut last) = (String::new(), ' ');
    for letter in name.chars() {
        if letter.is_uppercase() && last.is_lowercase() {
            spaced.push(' ');
        }
        spaced.push(letter);
        last = letter;
    }
    let name = spaced.to_lowercase();
    name.split(|letter: char| !letter.is_alphanumeric()).any(|word| WORDS.contains(&word)) || PHRASES.iter().any(|phrase| name.contains(phrase))
}

/// Whether a text beside something says that it is a secret, as in "Password:". A whole sentence about passwords does not.
pub fn is_secret_label(text: &str) -> bool {
    text.chars().count() < 40 && text.split_whitespace().count() <= 4 && is_secret_name(text)
}

const WORDS: [&str; 31] = [
    "password", "passwords", "passcode", "passphrase", "pin", "cvc", "cvv", "cvv2", "otp", "passwort", "kennwort", "kennung",
    "contraseña", "senha", "wachtwoord", "lösenord", "hasło", "tan", "ssn", "parola", "heslo", "salasana", "adgangskode", "passord",
    "şifre", "jelszó", "סיסמה", "סיסמא", "passkey", "mpin", "tpin",
];

const PHRASES: [&str; 27] = [
    "mot de passe", "security code", "card number", "verification code", "one-time code", "one time code", "recovery key",
    "secret key", "api key", "access key", "private key", "social security", "access token", "client secret", "recovery phrase",
    "seed phrase", "パスワード", "密码", "密碼", "비밀번호", "암호", "пароль", "كلمة السر", "كلمة المرور", "mật khẩu", "รหัสผ่าน", "product key",
];

/// High-precision check for credential tokens, private keys, signed tokens of the web, and payment card numbers.
pub fn is_secret_value(text: &str) -> bool {
    let letters: Vec<char> = text.chars().collect();
    letters.len() >= 10 && (has_private_key(text) || has_token(&letters) || letters.len() >= 13 && has_card_number(&letters))
}

fn has_private_key(text: &str) -> bool {
    text.match_indices("-----BEGIN ").any(|(at, begin)| {
        let rest = &text[at + begin.len()..];
        rest.find("PRIVATE KEY").is_some_and(|end| {
            rest[..end].chars().all(|letter| letter == ' ' || letter.is_ascii_uppercase() || letter.is_ascii_digit())
        })
    })
}

fn is_token(letter: char) -> bool {
    letter.is_ascii_alphanumeric() || letter == '_' || letter == '-'
}

fn has_token(text: &[char]) -> bool {
    (0..text.len()).filter(|at| *at == 0 || !is_token(text[at - 1])).any(|at| begins_token(&text[at..]))
}

fn begins_token(text: &[char]) -> bool {
    let run = |from: usize| text[from.min(text.len())..].iter().take_while(|letter| is_token(**letter)).count();
    let begins = |with: &str| with.chars().enumerate().all(|(index, letter)| text.get(index) == Some(&letter));
    const LONG: [&str; 7] = ["sk_live_", "sk_test_", "rk_live_", "github_pat_", "glpat-", "whsec_", "npm_"];
    if LONG.iter().any(|sign| begins(sign) && run(sign.len()) >= 6) {
        return true;
    }
    let is_one_of = |at: usize, letters: &str| text.get(at).is_some_and(|letter| letters.contains(*letter));
    if begins("gh") && is_one_of(2, "opsu") && text.get(3) == Some(&'_') && run(4) >= 6 {
        return true;
    }
    if begins("xox") && is_one_of(3, "abepr") && text.get(4) == Some(&'-') && run(5) >= 6 {
        return true;
    }
    if begins("sk-") && run(3) >= 16 {
        return true;
    }
    if begins("AKIA") {
        return text[4..].iter().take_while(|letter| letter.is_ascii_uppercase() || letter.is_ascii_digit()).count() == 16;
    }
    is_web_token(text)
}

/// Three parts with dots between them, of which the first two begin like a JSON object in base64.
fn is_web_token(text: &[char]) -> bool {
    let mut parts = text.split(|letter| *letter == '.');
    let mut next = |begin: &str| {
        parts.next().is_some_and(|part| {
            let length = part.iter().take_while(|letter| is_token(**letter)).count();
            part.iter().take(begin.len()).copied().eq(begin.chars()) && length >= begin.len() + 6 && (begin.is_empty() || length == part.len())
        })
    };
    next("eyJ") && next("eyJ") && next("")
}

/// Thirteen to nineteen digits, alone or in groups, whose last digit fits the others.
fn has_card_number(text: &[char]) -> bool {
    let mut at = 0;
    while at < text.len() {
        if !text[at].is_ascii_digit() || at > 0 && text[at - 1].is_ascii_alphanumeric() {
            at += 1;
            continue;
        }
        let mut end = at + 1;
        while end < text.len() {
            if text[end].is_ascii_digit() {
                end += 1;
            } else if matches!(text[end], ' ' | '-') && text.get(end + 1).is_some_and(char::is_ascii_digit) {
                end += 2;
            } else {
                break;
            }
        }
        let is_alone = !text.get(end).is_some_and(char::is_ascii_alphanumeric);
        // What comes behind the number, such as the month and year, may look like one more group of it.
        let ends = (at..end).filter(|place| matches!(text[*place], ' ' | '-')).chain(is_alone.then_some(end));
        if ends.into_iter().any(|end| is_card_number(&text[at..end])) {
            return true;
        }
        at = end;
    }
    false
}

fn is_card_number(text: &[char]) -> bool {
    let groups: Vec<&[char]> = text.split(|letter| matches!(letter, ' ' | '-')).collect();
    if groups.len() > 5 || groups.iter().any(|group| group.len() < 3) {
        return false;
    }
    let digits: Vec<u32> = text.iter().filter_map(|letter| letter.to_digit(10)).collect();
    if !(13..=19).contains(&digits.len()) || digits.iter().all(|digit| *digit == 0) {
        return false;
    }
    let sum: u32 = digits
        .iter()
        .rev()
        .enumerate()
        .map(|(place, digit)| if place % 2 == 0 { *digit } else { digit * 2 / 10 + digit * 2 % 10 })
        .sum();
    sum.is_multiple_of(10)
}

/// One cell of a row, after what stood before it.
#[derive(Debug, PartialEq, Eq)]
pub struct Cell {
    pub shown: String,
    pub is_secret: bool,
    pub next_label: String,
}

pub fn scrub_cell(text: &str, after: &str) -> Cell {
    if is_secret_label(after) || is_secret_value(text) {
        Cell { shown: "(hidden)".into(), is_secret: true, next_label: String::new() }
    } else {
        Cell { shown: text.into(), is_secret: false, next_label: text.into() }
    }
}

/// Whether any of these words that belong to one thing say that it is a secret.
pub fn is_any_secret<'a>(names: impl IntoIterator<Item = &'a str>) -> bool {
    names.into_iter().collect::<HashSet<_>>().into_iter().any(is_secret_name)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn knows_the_names_of_secrets() {
        for name in [
            "Password", "New password:", "PIN", "CVC", "Security code", "Kennwort", "Mot de passe", "One-time code", "API key", "密码",
            "newPassword", "apiKey", "סיסמה", "كلمة المرور",
        ] {
            assert!(is_secret_name(name), "{name}");
        }
        for name in ["Name", "Shipping address", "Pinned", "Opinion", "Spinning", "Notes", "Tangent", ""] {
            assert!(!is_secret_name(name), "{name}");
        }
    }

    #[test]
    fn a_sentence_about_passwords_hides_nothing() {
        assert!(is_secret_label("Password:"));
        assert!(!is_secret_label("We never ask for your password by mail"));
    }

    #[test]
    fn detects_secret_values() {
        // In two parts, so that nobody takes these for real ones.
        for (first, second) in [
            ("sk_", "live_1234567890abcdef"),
            ("sk_", "test_1234567890abcdef"),
            ("rk_", "live_1234567890abcdef"),
            ("sk-", "proj-1234567890abcdef1234"),
            ("ghp", "_1234567890abcdef"),
            ("gho", "_1234567890abcdef"),
            ("ghs", "_1234567890abcdef"),
            ("ghu", "_1234567890abcdef"),
            ("github_", "pat_11abcdef123456"),
            ("glpat", "-abcdef123456"),
            ("xoxb", "-1234567890-abcdef"),
            ("xoxp", "-1234567890-abcdef"),
            ("AKIA", "IOSFODNN7EXAMPLE"),
            ("whsec", "_1234567890abcdef"),
            ("npm_", "1234567890abcdef"),
            ("-----BEGIN ", "RSA PRIVATE KEY-----"),
            ("-----BEGIN ", "OPENSSH PRIVATE KEY-----"),
            ("eyJ", "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"),
            ("4111 1111 ", "1111 1111"),
            ("4242-4242-", "4242-4242"),
            ("3782 822463 ", "10005"),
            ("41111111", "11111111"),
            ("Card: 4242 4242 ", "4242 4242"),
            ("4242 4242 4242 ", "4242 12/28"),
        ] {
            assert!(is_secret_value(&format!("{first}{second}")), "{first}");
        }
    }

    #[test]
    fn ignores_ordinary_values() {
        for (first, second) in [
            ("", ""),
            ("Save ", "changes"),
            ("desk-lamp-12345678", "90abcdef"),
            ("sk-", "123"),
            ("AKIA", "12345"),
            ("4111 1111 ", "1111 1112"),
            ("0000 0000 ", "0000 0000"),
            ("1 2 3 4 5 6 7 ", "8 9 0 1 2 3"),
            ("2026-12-28 ", "14:30:00"),
            ("Order #", "123456789012"),
            ("eyJshort.", "eyJshort.sig"),
        ] {
            assert!(!is_secret_value(&format!("{first}{second}")), "{first}{second}");
        }
    }

    #[test]
    fn scrubs_secret_cells() {
        let label = scrub_cell("API Key", "");
        assert_eq!(label, Cell { shown: "API Key".into(), is_secret: false, next_label: "API Key".into() });
        let hidden = Cell { shown: "(hidden)".into(), is_secret: true, next_label: String::new() };
        assert_eq!(scrub_cell("hunter2", &label.next_label), hidden);
        assert_eq!(scrub_cell(&("sk_".to_owned() + "live_1234567890abcdef"), "Stripe"), hidden);
        assert_eq!(scrub_cell("Active", "Status"), Cell { shown: "Active".into(), is_secret: false, next_label: "Active".into() });
    }
}

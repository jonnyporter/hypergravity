//! Two pieces of work changed the same lines, and somebody wrote what stands there now.

use super::super::model::ArrivalState::{self, Arrived, Lost, Unclear};
use super::super::model::LandedStatus;
use super::Setup;
use crate::task;

struct Case {
    name: &'static str,
    /// What the merge has in place of the two lines, or of the two functions.
    result: &'static str,
    /// Lines of the first piece that count as lost, and how many count as changed later. One that got something added at its
    /// end is still there.
    missing: &'static [&'static str],
    changed: usize,
    state: ArrivalState,
}

const fn case(name: &'static str, result: &'static str, missing: &'static [&'static str], changed: usize, state: ArrivalState) -> Case {
    Case { name, result, missing, changed, state }
}

const HEAD: &str = r#"def total(items, country="us"):"#;
const END: &str = "    return round(result * rate(country), 2)";

const EDITS: [Case; 7] = [
    case("both wishes in one version", "def total(items, country=\"us\", discount=0):|    return round(result * rate(country), 2) - discount", &[], 2, Arrived),
    case("only the other side", "def total(items, discount=0):|    return result - discount", &[HEAD, END], 0, Lost),
    case("the other side with a remark", "def total(items, discount=0):  # in cents|    return result - discount", &[HEAD, END], 0, Lost),
    case("one of two lines forgotten", "def total(items, country=\"us\", discount=0):|    return result - discount", &[END], 1, Lost),
    case("names of its own", "def total(items, region=\"us\", rebate=0):|    return round(result * rate(region), 2) - rebate", &[], 2, Arrived),
    case("something new for both", "def total(items, options):|    return options.apply(result)", &[], 1, Unclear),
    case("neither of them", "def total(items):|    return result", &[HEAD, END], 0, Lost),
];

fn lines_that_were_written_anew(cases: &[Case]) {
    every_answer_is_right(cases, "", |case| {
        let (head, end) = case.result.split_once('|').expect("there are two lines");
        format!(
            r#"
change() {{ HEAD_LINE="$1" END_LINE="$2" perl -0pi -e 's/<<<<<<< .*?\n(.*?)=======\n.*?>>>>>>> .*?\n/$1/gs; s/def total\(.*/$ENV{{HEAD_LINE}}/g; s/(    for item in items:\n.*\n).*/$1$ENV{{END_LINE}}/g' src/cart.py; }}
first() {{ change '{HEAD}' '{END}'; }}
second() {{ change 'def total(items, discount=0):' '    return result - discount'; }}
both() {{ change '{head}' '{end}'; }}
"#
        )
    });
}

#[test]
fn lines_that_were_written_anew_are_not_lost() {
    lines_that_were_written_anew(&EDITS[..4]);
}

#[test]
fn lines_that_were_forgotten_are_lost() {
    lines_that_were_written_anew(&EDITS[4..]);
}

const FEET: &[&str] = &["def feet(height):", "    return round(height * 3.28084, 2)", ""];

const ADDITIONS: [Case; 5] = [
    case("both functions", "def feet(height):|    return round(height * 3.28084, 2)||def comma(text):|    return text.replace('.', ',')", &[], 0, Arrived),
    case(
        "both functions, one line written anew",
        "def comma(text):|    return text.replace('.', ',')||def feet(height):|    return comma(round(height * 3.28084, 2))",
        &[],
        1,
        Arrived,
    ),
    case("the other function, and that one changed", "def comma(text, sign=','):|    return text.replace('.', sign)", FEET, 0, Lost),
    case("a remark and the other function", "# How things are written.|def comma(text):|    return text.replace('.', ',')", FEET, 0, Lost),
    case("nothing", "", FEET, 0, Lost),
];

#[test]
fn of_two_new_functions_in_the_same_place_none_is_forgotten_in_silence() {
    let put = |text: &str| format!("print -r -- $'{}\\n' | cat start.py - > src/format.py", text.replace('\'', "\\'").replace('|', "\\n"));
    every_answer_is_right(&ADDITIONS, "print -r -- 'import os' > start.py; cp start.py src/format.py; commit 'A place for formats'", |case| {
        let (first, second) = (put(&FEET[..2].join("|")), put("def comma(text):|    return text.replace('.', ',')"));
        format!("first() {{ {first}; }}\nsecond() {{ {second}; }}\nboth() {{ {}; }}\n", put(case.result))
    });
}

fn every_answer_is_right(cases: &[Case], before: &str, functions: impl Fn(&Case) -> String + Sync) {
    let trouble: Vec<String> = task::side_by_side(cases, 3, |case| trouble_with(case, before, &functions(case))).into_iter().flatten().collect();
    assert!(trouble.is_empty(), "{}", trouble.join("\n"));
}

/// Once the second piece takes main in and sorts it out, and once the merge into main itself does.
fn trouble_with(case: &Case, before: &str, functions: &str) -> Vec<String> {
    let setup = Setup::new(&format!(
        r#"{functions}
{before}
agent agent-a; first; commit 'First'; agent agent-b; second; commit 'Second'
main; merge agent-a
at agent-b; git merge -q main > /dev/null || true; both; commit "Merge branch 'main' into agent-b"
main; merge agent-b
"#
    ));
    let mut trouble = vec![compared(case, &setup, "main~1..main^2")];
    let direct = Setup::new(&format!(
        r#"{functions}
{before}
agent agent-b; second; commit 'Second'; agent agent-a; first; commit 'First'
main; merge agent-b; git merge -q agent-a > /dev/null || true; both; commit "Merge branch 'agent-a'"
"#
    ));
    trouble.push(compared(case, &direct, "in main itself"));
    // What comes later changes nothing about it.
    direct.run("print -r -- '# later' >> src/cart.py; commit 'Later'");
    trouble.push(compared(case, &direct, "in main itself, and later"));
    trouble.into_iter().flatten().collect()
}

fn compared(case: &Case, setup: &Setup, place: &str) -> Option<String> {
    let arrival = setup.facts("agent-a").arrival;
    let gone = arrival.findings.iter().filter(|finding| finding.status == LandedStatus::Missing);
    let missing: Vec<&str> = gone.flat_map(|finding| &finding.lines).filter(|line| line.is_missing).map(|line| line.text.as_str()).collect();
    let is_right = arrival.state == case.state && missing == case.missing && arrival.changed == case.changed && arrival.missing == case.missing.len();
    let reasons: Vec<&str> = arrival.findings.iter().map(|finding| finding.reason.as_str()).collect();
    (!is_right).then(|| format!("{}, {place}: {:?}, missing {missing:?}, changed {}: {reasons:?}", case.name, arrival.state, arrival.changed))
}

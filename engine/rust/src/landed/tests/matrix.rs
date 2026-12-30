//! What the check says about every scenario, compared with the known answer.

use super::super::model::{LandedFinding, LandedStatus};
use super::super::source::Report;
use super::scenarios::{self, Scenario, Step, Truth};
use super::Setup;
use crate::task;

#[derive(Debug, PartialEq)]
enum Grade {
    Right,
    /// Lost work was shown, but only as "not certain" or under another label.
    Weak,
    Missed,
    FalseAlarm,
}

fn list(findings: &[&LandedFinding]) -> String {
    findings.iter().map(|finding| format!("{:?} {} [{}] {}", finding.status, finding.path, finding.source_id, finding.reason)).collect::<Vec<_>>().join("; ")
}

fn judge(report: &Report, scenario: &Scenario) -> (Grade, String) {
    let all: Vec<&LandedFinding> = report.findings.iter().collect();
    let outstanding: Vec<&LandedFinding> = all.iter().copied().filter(|finding| finding.status.is_outstanding()).collect();
    match scenario.truth {
        Truth::Kept { .. } if !outstanding.is_empty() => (Grade::FalseAlarm, list(&outstanding)),
        Truth::Kept { unclear } => {
            let count = all.iter().filter(|finding| finding.status == LandedStatus::Unclear).count();
            (if count > unclear { Grade::Weak } else { Grade::Right }, list(&all))
        }
        Truth::Lost { status, path, text } => {
            let has_text = |finding: &LandedFinding| text.is_empty() || finding.lines.iter().any(|line| line.is_missing && line.text.contains(text));
            let Some(hit) = all.iter().find(|finding| finding.path == possible(path) && has_text(finding)) else { return (Grade::Missed, list(&all)) };
            let others: Vec<&LandedFinding> = outstanding.into_iter().filter(|finding| finding.path != possible(path)).collect();
            if !others.is_empty() {
                return (Grade::FalseAlarm, format!("also {}", list(&others)));
            }
            (if hit.status == status { Grade::Right } else { Grade::Weak }, list(&all))
        }
    }
}

/// Names of files that Windows does not allow, and the nearest ones that it does.
const ODD: [(&str, &str); 5] =
    [("\\\"plan\\\"", "(plan)"), ("\"plan\"", "(plan)"), ("tab\\there", "tab here"), ("new\\nline", "new line"), ("[a]*.md", "[a].md")];

fn possible(text: &str) -> String {
    let odd = if cfg!(windows) { &ODD[..] } else { &[] };
    odd.iter().fold(text.to_string(), |text, (odd, plain)| text.replace(odd, plain))
}

fn trouble_with(scenario: &Scenario) -> Option<String> {
    let mut steps = scenario.steps.iter().peekable();
    // One shell is faster than two.
    let first = steps.next_if(|step| matches!(step, Step::Shell(_)));
    let setup = Setup::new(&first.map_or(String::new(), |(Step::Shell(script) | Step::Checkpoint(script))| possible(script)));
    for step in steps {
        match step {
            Step::Shell(script) => drop(setup.run(&possible(script))),
            Step::Checkpoint(folder) => setup.keep(folder),
        }
    }
    let report = setup.check(Some("main")).unwrap();
    let (grade, detail) = judge(&report, scenario);
    let expected = if scenario.is_known_weak() { Grade::Weak } else { Grade::Right };
    (grade != expected).then(|| format!("{}: {grade:?}: {detail}", scenario.name))
}

/// Looks at one part of the scenarios, so that no test takes minutes.
fn every_answer_is_right(scenarios: &[Scenario], part: usize, parts: usize) {
    let scenarios = &scenarios[(part - 1) * scenarios.len() / parts..part * scenarios.len() / parts];
    let trouble: Vec<String> = task::side_by_side(scenarios, 3, trouble_with).into_iter().flatten().collect();
    assert!(trouble.is_empty(), "{} of {}:\n{}", trouble.len(), scenarios.len(), trouble.join("\n"));
}

macro_rules! parts {
    ($($name:ident: $list:ident, $part:literal of $parts:literal;)*) => {
        $(#[test]
        fn $name() {
            every_answer_is_right(&scenarios::$list(), $part, $parts);
        })*
    };
}

parts! {
    lost_1: lost, 1 of 3;
    lost_2: lost, 2 of 3;
    lost_3: lost, 3 of 3;
    not_lost_1: not_lost, 1 of 4;
    not_lost_2: not_lost, 2 of 4;
    not_lost_3: not_lost, 3 of 4;
    not_lost_4: not_lost, 4 of 4;
    second_lost_1: second_lost, 1 of 2;
    second_lost_2: second_lost, 2 of 2;
    second_not_lost_1: second_not_lost, 1 of 2;
    second_not_lost_2: second_not_lost, 2 of 2;
    from_simulation: from_simulation, 1 of 1;
}

//! The hands of Hypergravity: the program that lets agents see and use the windows that the person allowed, and nothing
//! else. The helper asks it one line at a time over its input, and it answers over its output.

pub mod answer;
pub mod apps;
pub mod element;
pub mod geometry;
pub mod hands;
pub mod key;
pub mod machine;
pub mod menu;
pub mod numbers;
pub mod owner_input;
#[cfg(not(windows))]
pub mod other;
pub mod picture;
pub mod pointer;
pub mod question;
pub mod queue;
pub mod reading;
pub mod rules;
pub mod screen;
pub mod secret;
pub mod senses;
pub mod site;
pub mod stage;
pub mod thing;
pub mod trouble;
pub mod watch;
#[cfg(windows)]
pub mod win;

//! Whether finished work is still in the branch that it went into, and what became of it when it is not.

mod arrival;
mod canonical;
mod changed_files;
mod compare;
mod decision;
mod elsewhere;
mod facts;
mod finished;
mod follow;
mod former;
pub mod history;
mod mainline;
pub mod model;
mod order;
pub mod piece;
pub mod pieces;
mod places;
mod reader;
mod reasons;
pub mod reconcile;
mod removal;
mod route;
mod run;
mod segment;
pub mod source;
mod stretches;
mod survey;
mod target;
mod title;
mod verdict;
mod whole;
mod wording;

#[cfg(test)]
mod tests;

pub use facts::facts;

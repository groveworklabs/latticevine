//! `latticevine-verifier`: the only judge of whether Latticevine's steps are
//! verified. Every command answers on standard output in a versioned JSON
//! message, whose schema is generated from its type in `messages`.

mod messages;

use clap::{Parser, Subcommand};

#[derive(Parser)]
#[command(version, about)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Print this verifier's version as a `verifier_version/v1` message.
    Version,
}

fn main() -> Result<(), serde_json::Error> {
    match Cli::parse().command {
        Command::Version => println!(
            "{}",
            serde_json::to_string(&messages::VerifierVersion::current())?
        ),
    }
    Ok(())
}

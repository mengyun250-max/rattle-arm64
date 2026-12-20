// SPDX-License-Identifier: Apache-2.0
//! Read checked normal forms one at a time, reusing a single AnTT session.
//! Only use with trusted modules from the matching Rattle revision.
#![forbid(unsafe_code)]
use antt_elab::session::{CheckOptions, Verdict, try_check_path};
use antt_terms::native::{NativeRegistry, NativeSet};
use std::io::{self, BufRead, Write};
use std::path::Path;
#[global_allocator]
static ALLOCATOR: mimalloc::MiMalloc = mimalloc::MiMalloc;
fn main() -> Result<(), String> {
    // The kernel unwinds on a task budget and returns a typed refusal.
    // A page can be retried in smaller pieces. Keep the reason visible
    // without Rust's default "Box<dyn Any>" for these handled limits.
    let unexpected = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        if let Some(limit) = info
            .payload()
            .downcast_ref::<antt_terms::store::ResourceLimitExceeded>()
        {
            eprintln!("rattle-antt-query: {:?} limit {}", limit.resource, limit.limit);
        } else {
            unexpected(info);
        }
    }));
    antt_terms::with_large_stack(run)
}
fn run(stack: antt_terms::StackBudget) -> Result<(), String> {
    let name = std::env::args().nth(1).ok_or("expected module")?;
    let path = Path::new(&name);
    let src = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let mut limits = antt_terms::store::Limits::on(stack)
        .with_max_steps(4_000_000_000)
        .with_max_bytes(3584 << 20);
    limits.arena = Some(antt_terms::syntax::ArenaCapacity::with_nodes(54_000_000));
    let mut opts = CheckOptions::under(limits);
    opts.natives = NativeSet::none_of(NativeRegistry::new(antt_native::ALL));
    opts.shows_goals = |_, _| false;
    let checked =
        try_check_path(path, &src, opts).map_err(|e| format!("AnTT session refused {e:?}"))?;
    let verdict = checked.verdict();
    if !matches!(verdict, Verdict::Accepted) {
        return Err(format!("AnTT check failed {verdict:?}"));
    }
    let stdout = io::stdout();
    let mut out = stdout.lock();
    writeln!(out, "READY").map_err(|e| e.to_string())?;
    out.flush().map_err(|e| e.to_string())?;
    for input in io::stdin().lock().lines() {
        let s = input.map_err(|e| e.to_string())?;
        let answer = match checked.normal_form(&s) {
            Ok(value) => value,
            Err(e) => format!("ERROR {e:?}"),
        };
        writeln!(out, "{}", answer.len()).map_err(|e| e.to_string())?;
        out.write_all(answer.as_bytes())
            .and_then(|_| out.flush())
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

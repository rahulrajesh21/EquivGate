//! EquivGate Pilot: River Pilot's headless daemon and CLI with the EquivGate modules compiled in.
//! Same commands as `river-pilot-daemon` (`run`, `start`, `sign-in`, `cli thread new ...`).

use std::sync::Arc;

use equivgate_pilot::checks::{Checks, ChecksModule};

fn main() -> anyhow::Result<std::process::ExitCode> {
    river_pilot_daemon::panic_hook::install();
    // Before anything reads a directory, a keychain item or a service name: the module brings its flavor.
    river_pilot_core::modules::register(Arc::new(equivgate_pilot::EquivGateModule))?;
    river_pilot_core::modules::register(Arc::new(Checks(ChecksModule::new(None))))?;
    river_pilot_core::modules::register(Arc::new(equivgate_pilot::mapper::Mapper))?;
    river_pilot_harness::tool_parent::run_or_enable();
    river_pilot_daemon::main()
}

# Helper startup

The CLI takes the instance lock and cleans up orphan commands before running the app.
FastAPI checks scopes on the initial routes before lifespan. The app-owned helper starts
building the remaining routes on the first request, normally health. These handlers use
the same guards and state. The event loop publishes the additional routes together only
after scope verification. Only GET health, sessions, projects and pending can proceed
during that build. Other HTTP calls and sockets await the shared task. Keep middleware,
exception handlers and lifespan hooks in the initial set. Terminal and stdio register
everything up front.

Host keys and database migrations precede model access and agent reconciliation.
Reconciliation closes abandoned approvals and questions before the list is visible.
Project settings feed work recovery, then steps and races attach their observers.
File keys precede search and widget scrubbing. Places loads peers and SSH records
before move fencing. Only the local model and remote-origin scan runs independently.
Place reads wait for that first bounded scan. Closing the registry cancels the scan.

Move locks and tool settings precede night and rule recovery. The scheduler uses the
recovered work keeper, agent, projects and power probe. Terminals and deletion recovery
precede relay startup and the phone door. Local HTTP waits for the full lifespan setup.

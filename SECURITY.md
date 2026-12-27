# Reporting a security problem

Use **Security** on this repository on GitHub and select **Report a vulnerability**
under Advisories. Keep the report private. If the button is unavailable, please
wait for private reporting to be enabled. Do not open a public issue or pull request.

Include the version or commit, platform, prerequisites, smallest reproduction,
expected protection and actual impact. Use a made-up project and test accounts.
Remove pairing codes, keys, tokens, environment values and personal paths from
logs and pictures. Test only on equipment and accounts you control.

## Scope

We want reports about the encrypted channel, pairing and revocation, relay rooms
and notifications, helper routes and caller rights, command and file sandboxing,
key storage, exposure of secrets including .env, confirmation bypasses, and
update signing, verification and installation.

## Boundaries

The [channel](CHANNEL.md) authenticates paired devices and protects message
contents in transit. An intermediary can interrupt service. The [relay](WORMHOLE.md)
can see addresses, rooms, sizes and timing. Someone who sees an unused pairing
code can race the phone. Check the paired list and revoke unknown devices.
An unlocked phone exposes what the app can show. A copy of the Mac settings can
let someone impersonate the Mac to its phones if they can intercept traffic.

An agent can act with the access you give it. Auto mode can run commands without
asking. A confirmation cannot establish that the code it runs is safe. External
tools have their own permissions and remote providers can receive the material
you share. Secret filters cannot recognize every sensitive string. Keep unrelated
credentials outside the workspace. The app cannot protect against a compromised
operating system or arbitrary programs running with your account's access.

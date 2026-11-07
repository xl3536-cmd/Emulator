# Public source privacy audit

Run these commands from `full-stack-emulator` with Node.js installed:

```bash
node tools/git_privacy.mjs --working-tree
node tools/git_privacy.mjs --staged
node tools/git_privacy.mjs --history
```

The working-tree check reads every existing tracked file and every untracked file
Git would include, regardless of extension. The staged check reads the actual
index, including files deleted locally whose deletion has not been staged.
The history check reads reachable blobs, commit messages, author metadata and
annotated tags across local branches and tags. Findings report categories and
locations without printing secret values. All findings require review.

Checks cover project identifiers, installation pump names and device instances,
IPv4/IPv6 addresses, personal paths and emails, credential assignments, common
access tokens, private keys, credentials in URLs, MAC addresses, unexpected hosts,
private/generated files, binary files, symlinks and submodules. Loopback addresses,
reserved documentation addresses, wildcard/broadcast constants and reviewed public dependency URLs are allowed.
Manufacturer names and public protocol terminology remain in the source.

Local configuration, runtime snapshots, recorded CSVs, wiring/calibration
spreadsheets, installation-only `backend/tools` utilities, deployment secrets,
private keys, backups, dependencies and build output are ignored. Ignoring a file
does not remove an already tracked copy or an older committed version.
Physical-routing mode JSON files, local startup-binding defaults and their
installation regression fixture are also excluded. Synchronized replay requires
these files and actual startup bindings locally; the public source reports missing
configuration instead of assuming a physical layout.

The public pump examples use Pump 1 through Pump 8, synthetic device instances,
and `Pump_1` through `Pump_8` recording prefixes. Configure actual identities in
local configuration. Existing private CSV headers can be supplied using each
pump's `recording_prefix` field. External controllers must use matching identities.

## Existing repository status

Existing history and an unchanged index can contain project identifiers,
installation details, network addresses, personal paths and author identities.
**Do not publish history on the strength of a passing working-tree check.**
The cleanup does not stage changes, rewrite history,
change a remote, create a commit or push anything.

To prepare a separate source folder without the old Git metadata:

```bash
node tools/git_privacy.mjs --export ../.public-release/source
node tools/git_privacy.mjs --directory ../.public-release/source
```

The destination's parent must exist; an existing destination is never overwritten.
The exporter audits the candidate file set, snapshots and rescans the exact bytes,
and copies those files without `.git`. The directory check reads every exported
file, including hidden files, independently of Git. Initialize a new repository inside the
exported folder, review the new Git author identity, stage its files, then run
`--staged` and `--history` there before pushing to a new remote. Do not copy the
original `.git` directory into it. Publishing to the existing remote would require
a separate decision about its previous history and other copies.

The legacy `python tools/public_release.py --output ../emulator-public.zip`
command also requires the Node.js working-tree audit. It creates a source archive;
it does not sanitize existing Git history.

The backend generates a generic `backend/emulator_config.json` on first start.
Controller and mocker URLs default to localhost. The backend does not load
`backend/.env.example` automatically; export those variables in your environment.
The API controls hardware and has no authentication layer; its startup examples
bind to loopback.

Detection is heuristic. A passing check means no configured detector matched;
it cannot certify that every proprietary behavior or identifying fact is absent.

# VMs plugin

The test VMs that lc_sensor's `vmtop.py` watches, in Google Cloud and on the UTM Macs, as a page in mute. It shows the same numbers as vmtop, drawn for a browser:
- a table grouped by Google Cloud and by Mac, with the OS as Platform, Arch and Version ("Windows Server 2025" on x86_64 is Windows / x86_64 / Server 2025);
- who each VM is for, in its Owner column (below), which vmtop does not show;
- a one-hour CPU, memory and sensor graph per VM;
- the cost since each VM started, and per hour;
- vmtop's notes.

Click a VM for its machine type, address (with a copy-able `ssh` line), disks, larger graphs and full notes.

## Owner

The Owner column says whose each VM is, the first of:
- a Google Cloud VM's `owner` label, which lc_sensor's Terraform sets (`TF_VAR_name_prefix`, else the SSH user). A session's prefix ends with four hex digits (`maxime-b183`, from `sensor_vms.py prefix`): the column shows the person, `maxime`, and its tooltip and the VM's details the whole label;
- the owner a UTM VM's name ends with (`mac26-arm64-<channel>-<owner>`, read by vmtop's `utm_common.vm_owner`);
- for a Google Cloud VM without the label (one made by hand), the account that created it: the `compute.instances.insert` entry of the project's Admin Activity audit log, which Google keeps 400 days. The column shows the part before the `@`.

The audit log is not asked for a VM with the label: Terraform creates its VMs with a service account (`sensor-test-runner`), which is what the log names. It is asked through `gcloud logging read`, with the plugin's account or credentials, once per VM, on a thread of its own: a search that finds nothing reads all 400 days, about 20 s. A failure is asked again 10 minutes later, and the VM's details say why (reading the audit log needs `roles/logging.viewer` on the project).

Click a column's heading to sort the VMs of each group by it: names and versions A to Z, numbers biggest first. Click again to reverse; a third click goes back to vmtop's order. Drag a heading's right edge to make its column wider or narrower (what no longer fits is cut short); double-click the edge to let the column fit its contents again. mute's server keeps the sort and the widths, so every browser shows the same.

Drag the bottom edge of any row to make every row taller or shorter. The graphs grow with the rows, and get their time axis once there is room. mute's server keeps the height; double-click the edge to go back to the default.

It adds:
- a button with a server icon to the activity bar, under the Explorer. The button opens the table, which takes the whole width: the side panel steps aside. Another activity button (or Alt ⇧ F) brings that side panel back next to the table, and the VMs button takes it away again;
- `g v`;
- VMs in the phone's bottom bar, where the VMs are cards.

## Turning it on

Add a `[plugins.vms]` table to `~/.config/mute/config.toml`, then restart mute. Without the table, mute has no VMs view and never runs vmtop.

```toml
[plugins.vms]
vmtop = "~/lc_sensor/test/infrastructure/vms/vmtop.py"   # required
project = "lc-developers"     # GCP project (default: vmtop's: GCPVMS_PROJECT, else lc-developers)
interval = 10                 # seconds between polls (default: vmtop's, 10)
all = false                   # also stopped and suspended VMs, which still pay for their disks
gcp = true                    # the GCP project's VMs
utm = true                    # the UTM Macs' VMs
utm_configs = []              # UTM service config files, one per Mac (default: every Mac utm_client.py knows)
ssh = true                    # SSH to the VMs your keys log in to, for their sensor's CPU and memory
ssh_keys = ""                 # which public keys are yours (default: vmtop's, ~/.ssh/*.pub)
account = ""                  # gcloud account to use (default: gcloud's active one)
credentials = ""              # a service account key file for gcloud, instead of the account
quota_project = ""            # project the price catalog's API quota is charged to (vmtop's GCPVMS_QUOTA_PROJECT)
gcloud = ""                   # the gcloud program (default: found on PATH, or in Homebrew's and the SDK's usual places)
idle_minutes = 5              # stop polling this long after the last page looked
```

`enabled = false` turns it off and keeps the settings. `path = "…"` loads the plugin from another folder.

An unknown key, or a missing `vmtop`, keeps the plugin from loading. mute starts anyway, and the bell says why.

## How it runs

`vmtop_feed.py` imports `vmtop.py` from where it is, without changing it, and runs vmtop's own pollers the way its watch loop does. Instead of drawing the table, it prints one JSON line per poll.

`plugin.py` runs the feed only while a page shows the VMs. The page asks `GET /api/plugins/vms` every 5 s, and that asking keeps it going. The feed stops `idle_minutes` after the last ask.

So nobody's Macs are asked for `top`, and Google for metrics, every 10 s for a view nobody has open. When the feed stops, it deletes the UTM subscriptions it holds, as vmtop does on Ctrl-C.

The first poll takes a few seconds. The Macs' VMs come with the next poll after they answer.

Each setting is passed on as vmtop's or gcloud's own:
- `account` becomes `CLOUDSDK_CORE_ACCOUNT`;
- `credentials` becomes `CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE`;
- `quota_project` becomes `GCPVMS_QUOTA_PROJECT`;
- the rest become the feed's command-line options.

SSH logs in the way vmtop does: with your agent and `~/.ssh/config`.

What the feed uses of vmtop:
- `Api`, `CatalogLoader`, `Poller`, `SensorProber`, `UtmWatcher`;
- `estimate`, `guest_notes`, `mac_note`, `every_vm`, `read_guest_attributes`, `own_public_keys`;
- `parse_vm`, which it wraps to keep each VM's `owner` label (vmtop reads the labels but keeps only `purpose`), and `utm_common.vm_owner`;
- a few constants.

If vmtop renames one of these, the feed stops with an error. The page shows the error, and `state/mute.log` has the traceback.

## Files

- `plugin.py`: the server's part (the feed's life, `GET /api/plugins/vms`).
- `vmtop_feed.py`: vmtop's pollers, printing JSON. `--once` prints one poll and exits, for trying it by hand:
  ```sh
  python3 vmtop_feed.py --vmtop ~/lc_sensor/test/infrastructure/vms/vmtop.py --once --no-ssh
  ```
- `static/plugin.js`, `static/plugin.css`: the page's part.
- `../../tests/fake/vmtop.py`: a stand-in vmtop with made-up VMs, which the test server uses, with `../../tests/fake/bin/gcloud` for the audit log.

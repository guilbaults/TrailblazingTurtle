# Test fixtures

The repository contains a self-contained test stack for the Django
tests. The stack has a local MariaDB server with a Slurm database
fixture. It also has a local Prometheus with the historical metrics
of a production job.
Docker builds the test container from the production image
(Containerfile). The tests run the code that the image carries.
The tests do not access the production databases, Prometheus or
LDAP.

```
mariadb          MariaDB 10.11, databases userportal_test and slurmdbtest
prometheus-prepare  one-shot promtool import of prometheus/fixture.prom
prometheus       Prometheus 3.16 serving the imported TSDB blocks
app              the portal, runs the tests (or serves the portal)
```

## Running the tests

The host needs Docker. Run the script from the repository root:

```
bash tests/run-tests.sh           # start the stack, run the tests, tear down
bash tests/run-tests.sh --keep    # leave the stack running afterwards
```

With `--keep`, the portal serves on <http://localhost:8899>.
The public pages work without a login. The `/secure/` pages need a
logged in user. For example, set the `REMOTE_USER=someuser@...`
environment variable on the app service (see `docs/development.md`).
The script skips the database creation and the Prometheus import on
the next run.

The run applies the following changes:

- `userportal/settings/999-ci-tests.py` — Django applies this file
  only when the `CI_TESTS` environment variable is present. The file
  sets the database aliases, the Prometheus URL, the
  `cluster='testcluster'` filter, the fixture cluster values and the
  exporter and cost settings that the tests expect.
- `example/local-ci.py` — the app service copies this file to
  `userportal/local.py` before it starts the server. The file
  replaces the LDAP dependent helpers (`username_to_uid`,
  `LdapAllocation`, ...) with static values for the fixture users.

## The fixture data

### Slurm database

`slurmdb/generate_schema.py` generates `slurmdb/schema.sql` from the
`slurm` Django models of the testcluster fixture cluster.
`slurmdb/schema.sql` and `slurmdb/data.sql` create 2 accounts, 2
user associations and 3 jobs for the fixture user `user01`
(uid 1001):

| job | name | state | nodes | resources |
|-----|------|-------|-------|-----------|
| 1 | fixture-gpu-job | completed | compute1 | 8 cores, 100G, 1 H100 |
| 2 | fixture-cpu-job | completed | compute2 | 4 cores, 16G |
| 3 | fixture-running-job | running | compute3, compute4 | 16 cores, 64G |

### Prometheus

`prometheus/fixture.prom` contains the relabeled historical data of
the production job 28767822 (user `sigui4`, account
`cc-debug_gpu`). The job ran on node `compute1` from 2026-12-07
20:45 to 21:45 UTC.
The script relabels the user, jobid, account, cluster and hostname
values to the testcluster identity. It drops the `consortia`,
`datacenter` and `rule_cluster` labels:

| source | fixture |
|--------|---------|
| `sigui4` | `user01` |
| job `28767822` | job `1` |
| `cc-debug_gpu` | `def-user01_cpu` |
| `rorqual` | `testcluster` |
| `*.rorqual.calcul.quebec` | `*.test.example.com` |
| `rg31603`-`rg31606` | `compute1`-`compute4` |
| `lustre08`-`lustre10` | `fs1`-`fs3` |

The file contains the following series:

- the `slurm_job_*` per-job metrics
- the `lustre_job_*` metrics
- the `node_*` metrics of `compute1`
- the `slurm_job:...` user and account aggregates

The `slurm_account_levelfs` account priority series is a synthetic
constant. `generate_fixture.py` generates the series when the source
has none (see the fallback in the script).

`prometheus/generate_fixture.py` regenerates `fixture.prom` from the
production Thanos. The script reads the credentials from the
environment. It does not store them in the repository:

```
PROM_URL=https://thanos.example.com \
PROM_USER=... PROM_PASSWORD=... \
python3 tests/fixtures/prometheus/generate_fixture.py
```

`promtool tsdb --experimental create-blocks-from openmetrics`
(Prometheus 3.16 and later) reads this format. The file contains
bare sample lines. Each line carries a timestamp in seconds. The
file has no TYPE lines and no comments. It ends with a `# EOF` line.

### The timestamps

The fixture data is a historical snapshot. The tests that query
with the default window query the data ending at the current time,
so the snapshot ages out of the window and those tests fail.
`tests/run-tests.sh` keeps the data current: it computes
`FIXTURE_SHIFT` from the newest timestamp of `fixture.prom`,
the `prometheus-prepare` service adds it to every sample, and the
script adds the same value to the slurmdb job times, so the job
window and the metric window stay aligned. A plain `docker compose
up` imports the data unshifted. The tests then remain valid for
7 days after the snapshot.
After a regeneration, delete the `prom-data` volume to force a
re-import, and remove the mariadb container so that the script
reloads and re-shifts the job times. The `prometheus-prepare`
service skips the import when blocks are already present:

```
docker compose -f tests/fixtures/docker-compose.yml rm -f -s prometheus prometheus-prepare
docker volume rm fixtures_prom-data
docker compose -f tests/fixtures/docker-compose.yml up -d
```

## Regenerating the Slurm schema

Run `slurmdb/generate_schema.py` inside the app container.
The script uses the Django models to build the DDL:

```
docker compose -f tests/fixtures/docker-compose.yml exec app \
  /opt/userportal-env/bin/python tests/fixtures/slurmdb/generate_schema.py > tests/fixtures/slurmdb/schema.sql
```

The generated SQL uses `longtext` for some columns. MariaDB rejects
`longtext` as a primary key. The script therefore outputs
`varchar(255)`.

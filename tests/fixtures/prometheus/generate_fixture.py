#!/usr/bin/env python3
"""Generate the Prometheus test fixture from the production Thanos.

The script writes the fixture file from the data of the rorqual job
28767822 (user sigui4, account cc-debug_gpu). The job ran on node
rg31603 (8 cores + 1 H100 GPU) from 2026-12-07 20:45 to 21:45 UTC.
See ../README.md for the relabeling mapping.

Usage. The script reads the credentials from the environment.
It does not store them:

    PROM_URL=https://thanos.example.com \
    PROM_USER=... PROM_PASSWORD=... \
    python3 tests/fixtures/prometheus/generate_fixture.py [output-file]

The prometheus-prepare compose service loads the output file into
the test Prometheus.
`promtool tsdb --experimental create-blocks-from openmetrics`
(Prometheus 3.16 and later) reads this format. The file contains
bare sample lines. Each line carries a timestamp in *seconds*.
The file has no TYPE lines and no comments.
It ends with a `# EOF` line.
"""

import json
import os
import sys
import urllib.parse
import urllib.request

PROM_URL = os.environ.get('PROM_URL', '')
PROM_USER = os.environ.get('PROM_USER', '')
PROM_PASSWORD = os.environ.get('PROM_PASSWORD', '')

WINDOW_START = '2026-12-07T20:45:00Z'
WINDOW_END = '2026-12-07T21:45:00Z'
STEP = '60s'

SOURCE_JOB = '28767822'
SOURCE_USER = 'sigui4'
SOURCE_ACCOUNT = 'cc-debug_gpu'
SOURCE_NODE = 'rg31603.rorqual.calcul.quebec'
NODE_EXPORTER_INSTANCE = SOURCE_NODE + ':9100'

# Prometheus selectors with the production label values.
# The script runs one query_range per selector.
SELECTORS = [
    # Per-job metrics of the slurm-job-exporter.
    '{__name__=~"slurm_job_.*", slurmjobid="%s"}' % SOURCE_JOB,
    # Lustre metrics of the job.
    '{__name__=~"lustre_job_.*", jobid="%s"}' % SOURCE_JOB,
    # Node-level metrics of the node where the job ran.
    'node_network_receive_bytes_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_network_transmit_bytes_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_disk_read_bytes_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_disk_write_bytes_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_disk_reads_completed_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_disk_writes_completed_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_infiniband_port_data_received_bytes_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_infiniband_port_data_transmitted_bytes_total{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_filesystem_size_bytes{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    'node_filesystem_avail_bytes{instance="%s"}' % NODE_EXPORTER_INSTANCE,
    # User and account aggregates.
    # The user and account pages query these series.
    'slurm_job:used_core:sum_user_account{user="%s", account="%s"}' % (SOURCE_USER, SOURCE_ACCOUNT),
    'slurm_job:allocated_core:count_user_account{user="%s", account="%s"}' % (SOURCE_USER, SOURCE_ACCOUNT),
    'slurm_job:allocated_memory:sum_user_account{user="%s", account="%s"}' % (SOURCE_USER, SOURCE_ACCOUNT),
    'slurm_job:max_memory:sum_user_account{user="%s", account="%s"}' % (SOURCE_USER, SOURCE_ACCOUNT),
    'slurm_job:rss_memory:sum_user_account{user="%s", account="%s"}' % (SOURCE_USER, SOURCE_ACCOUNT),
    'slurm_job:process_usage:sum_account{account="%s"}' % SOURCE_ACCOUNT,
    'slurm_job:allocated_gpu:count_user_account{user="%s", account="%s"}' % (SOURCE_USER, SOURCE_ACCOUNT),
    'slurm_job:used_gpu:sum_user_account{user="%s", account="%s"}' % (SOURCE_USER, SOURCE_ACCOUNT),
    # Account priority (level of free shares).
    # The accountstats priority graph queries this series.
    'slurm_account_levelfs{account="%s"}' % SOURCE_ACCOUNT,
]

# Value replacements. The script applies them to every label value,
# in the given order.
# The list relabels the production identity to the testcluster
# identity. The CI settings match the new values.
VALUE_RELABELS = [
    (SOURCE_USER, 'user01'),
    (SOURCE_JOB, '1'),
    (SOURCE_ACCOUNT, 'def-user01_cpu'),
    ('rorqual.calcul.quebec', 'test.example.com'),
    ('rorqual', 'testcluster'),
    ('lustre08', 'fs1'),
    ('lustre09', 'fs2'),
    ('lustre10', 'fs3'),
    ('rg31603', 'compute1'),
    ('rg31604', 'compute2'),
    ('rg31605', 'compute3'),
    ('rg31606', 'compute4'),
]

# Labels that the script drops from every series.
DROPPED_LABELS = ['consortia', 'datacenter', 'rule_cluster']

# Metric name replacements. node_exporter renamed these metrics.
# The app still queries the old names.
METRIC_RENAMES = {
    'node_disk_reads_completed_total': 'node_disk_read_completed_total',
    'node_disk_writes_completed_total': 'node_disk_write_completed_total',
    'node_infiniband_port_data_received_bytes_total': 'node_infiniband_port_data_receive_bytes_total',
    'node_infiniband_port_data_transmitted_bytes_total': 'node_infiniband_port_data_transmit_bytes_total',
}


def relabel_name(name):
    return METRIC_RENAMES.get(name, name)


def relabel_labels(metric):
    labels = {}
    for key, value in metric.items():
        if key == '__name__':
            continue
        if key == 'replica':
            # Thanos internal label. The tests do not use it.
            continue
        if key in DROPPED_LABELS:
            continue
        for old, new in VALUE_RELABELS:
            value = value.replace(old, new)
        labels[key] = value
    return labels


def query_range(query):
    if not PROM_URL:
        sys.exit('PROM_URL environment variable is required')
    params = urllib.parse.urlencode({
        'query': query,
        'start': WINDOW_START,
        'end': WINDOW_END,
        'step': STEP,
    }).encode()
    req = urllib.request.Request(
        PROM_URL.rstrip('/') + '/api/v1/query_range',
        data=params,
        headers={'Content-Type': 'application/x-www-form-urlencoded'},
    )
    if PROM_USER:
        import base64
        token = base64.b64encode(('%s:%s' % (PROM_USER, PROM_PASSWORD)).encode()).decode()
        req.add_header('Authorization', 'Basic ' + token)
    with urllib.request.urlopen(req, timeout=300) as f:
        data = json.load(f)
    if data['status'] != 'success':
        sys.exit('query failed: %s' % data)
    return data['data']['result']


def format_labels(labels):
    return ','.join('%s="%s"' % (k, v) for k, v in sorted(labels.items()))


def format_timestamp(ts_s):
    # The timestamp uses integer seconds and a millisecond fraction.
    # `promtool tsdb create-blocks-from openmetrics` expects this
    # format.
    return '%d.%03d' % (int(ts_s), int(round((ts_s - int(ts_s)) * 1000)))


def main():
    output = sys.argv[1] if len(sys.argv) > 1 else 'fixture.prom'

    # series data: metric name -> list of (labels, [(timestamp_s, value), ...])
    series = {}
    for selector in SELECTORS:
        for result in query_range(selector):
            name = relabel_name(result['metric']['__name__'])
            labels = relabel_labels(result['metric'])
            key = (name, tuple(sorted(labels.items())))
            samples = []
            for ts, value in result['values']:
                if value in ('NaN', '+Inf', '-Inf'):
                    continue
                samples.append((float(ts), float(value)))
            if samples:
                series.setdefault(key, samples)

    # Generate a synthetic slurm_account_levelfs series if the
    # source has none for the account. Not every cluster runs the
    # exporter that provides the series.
    # The accountstats priority graph needs data to plot.
    # The script extends the series a few hours beyond the job
    # window. The graph queries 90 days with a step of about
    # 4.32 h. The series must span more than one step. Then a
    # step point falls inside the series.
    key = ('slurm_account_levelfs', ('account', 'def-user01_cpu'), ('cluster', 'testcluster'))
    if key not in series:
        import datetime
        start = datetime.datetime.fromisoformat(WINDOW_START.replace('Z', '+00:00')) - datetime.timedelta(hours=2)
        stop = datetime.datetime.fromisoformat(WINDOW_END.replace('Z', '+00:00')) + datetime.timedelta(hours=3)
        samples = []
        ts = start
        while ts <= stop:
            samples.append((ts.timestamp(), 4000000))
            ts += datetime.timedelta(seconds=60)
        series[key] = samples

    with open(output, 'w') as f:
        for (name, labels) in sorted(series):
            label_str = format_labels(dict(labels))
            for ts_s, value in series[(name, labels)]:
                f.write('%s{%s} %r %s\n' % (name, label_str, value, format_timestamp(ts_s)))
        f.write('# EOF\n')

    total_samples = sum(len(v) for v in series.values())
    print('wrote %s: %d series, %d samples' % (output, len(series), total_samples))


if __name__ == '__main__':
    main()

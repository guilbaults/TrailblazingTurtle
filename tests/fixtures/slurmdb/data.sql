-- Fixture data for the slurm database.
-- tests/run-tests.sh loads this file with the mysql client,
-- after schema.sql.
--
-- The file creates 2 accounts, 2 user associations and 3 jobs for
-- the fixture user user01 (uid 1001):
--   job 1: finished GPU job. Its metrics are in prometheus/fixture.prom.
--   job 2: older finished CPU job. Prometheus has no data for it.
--   job 3: running job.
--
-- The table and column names match schema.sql (the Django slurm
-- models of the testcluster fixture cluster).

INSERT INTO `acct_table`
    (`creation_time`, `mod_time`, `deleted`, `name`, `description`, `organization`)
VALUES
    (1796673600, 1796673600, 0, 'def-user01_cpu', 'Fixture CPU allocation for user01', 'fixture'),
    (1796673600, 1796673600, 0, 'def-admin', 'Fixture allocation for admin', 'fixture');

INSERT INTO `testcluster_assoc_table`
    (`id_assoc`, `creation_time`, `mod_time`, `deleted`, `is_def`, `user`, `acct`,
     `partition`, `parent_acct`, `shares`, `max_jobs`, `max_jobs_accrue`,
     `min_prio_thresh`, `max_submit_jobs`, `max_tres_pj`, `max_tres_pn`,
     `max_tres_mins_pj`, `max_tres_run_mins`, `max_wall_pj`, `grp_jobs`,
     `grp_jobs_accrue`, `grp_submit_jobs`, `grp_tres`, `grp_tres_mins`,
     `grp_tres_run_mins`, `grp_wall`, `priority`, `def_qos_id`, `qos`, `delta_qos`)
VALUES
    (1, 1796673600, 1796673600, 0, 1, 'user01', 'def-user01_cpu', 'main', 'def',
     1000, 0, 0, 0, 0, '', '', '', '', 0, 0, 0, 0, '', '', '', 0,
     4000000, 1, '', ''),
    (2, 1796673600, 1796673600, 0, 1, 'admin', 'def-admin', 'main', 'def',
     1000, 0, 0, 0, 0, '', '', '', '', 0, 0, 0, 0, '', '', '', 0,
     4000000, 1, '', '');

INSERT INTO `testcluster_job_table`
    (`job_db_inx`, `mod_time`, `deleted`, `account`, `array_max_tasks`,
     `array_task_pending`, `cpus_req`, `derived_ec`, `derived_es`, `exit_code`,
     `flags`, `job_name`, `id_assoc`, `id_array_job`, `id_array_task`, `id_job`,
     `id_qos`, `id_resv`, `id_wckey`, `id_user`, `id_group`, `kill_requid`,
     `state_reason_prev`, `mcs_label`, `mem_req`, `nodelist`, `nodes_alloc`,
     `partition`, `priority`, `state`, `timelimit`, `time_submit`,
     `time_eligible`, `time_start`, `time_end`, `time_suspended`, `gres_used`,
     `wckey`, `work_dir`, `tres_alloc`, `tres_req`, `submit_line`)
VALUES
    (1, 1796679450, 0, 'def-user01_cpu', 1, 0, 8, 0, '0:0:0', 0, 0,
     'fixture-gpu-job', 1, 0, 0, 1, 1, 0, 0, 1001, 1001, 0, 0, '',
     107374182400, 'compute1', 1, 'gpu', 4000000, 3, 3600, 1796676000,
     1796676000, 1796676570, 1796679450, 0, 'gpu:h100:1', '', '/home/user01',
     '1001=1', '1=8,2=107374182400,4=1',
     'sbatch --job-name=fixture-gpu-job --cpus-per-task=8 --mem=100G --gres=gpu:1 -t 1:00:00'),
    (2, 1796490060, 0, 'def-user01_cpu', 1, 0, 4, 0, '0:0:0', 0, 0,
     'fixture-cpu-job', 1, 0, 0, 2, 1, 0, 0, 1001, 1001, 0, 0, '',
     17179869184, 'compute2', 1, 'main', 4000000, 3, 3600, 1796486400,
     1796486400, 1796486460, 1796490060, 0, '', '', '/home/user01',
     '', '1=4,2=17179869184,4=1', 'sbatch --job-name=fixture-cpu-job -c 4 -t 1:00:00'),
    (3, 1796680680, 0, 'def-user01_cpu', 1, 0, 16, 0, '0:0:0', 0, 0,
     'fixture-running-job', 1, 0, 0, 3, 1, 0, 0, 1001, 1001, 0, 0, '',
     68719476736, 'compute3,compute4', 2, 'main', 4000000, 1, 14400,
     1796680500, 1796680500, 1796680680, 0, 0, '', '', '/home/user01',
     '', '1=16,2=68719476736,4=2', 'sbatch --job-name=fixture-running-job -c 16 -t 4:00:00');

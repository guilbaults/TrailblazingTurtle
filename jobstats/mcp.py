"""An MCP (Model Context Protocol) endpoint to query the job statistics.

It implements a stateless MCP server with the Streamable HTTP transport:
the client POSTs JSON-RPC 2.0 requests and gets JSON-RPC 2.0 responses,
without a session or an SSE stream.

The client authenticates with a portal API token:

    Authorization: Token <token>

A regular user can only query their own jobs and the jobs of the accounts
they are member of, a staff user can query the jobs of any user.
"""

import json

from datetime import datetime

from django.conf import settings
from django.db.models import ObjectDoesNotExist
from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from rest_framework import exceptions as drf_exceptions

from mcp import types

from knox.auth import TokenAuthentication as KnoxTokenAuthentication

from tokens.auth import touch_last_used

from slurm.models import AssocTable, JobTable
from userportal.common import compute_allocations_by_user, uid_to_username, username_to_uid
from userportal.exceptions import PrometheusUnavailable

import jobstats.views as jobstats_views
import top.views as top_views

# A single request is limited so that it does not saturate the worker
# threads and Prometheus
MAX_BODY_SIZE = 1024 * 1024
MAX_BATCH_SIZE = 10

# The protocol versions that this endpoint implements. The client sends the
# version it wants to use in the initialize request: the server must answer
# with a version the client knows, or the client aborts the connection and
# falls back to its own OAuth flow
SUPPORTED_PROTOCOL_VERSIONS = [
    '2024-11-05',
    '2025-03-26',
    '2025-06-18',
    '2025-11-25',
    types.LATEST_PROTOCOL_VERSION,
]


class ToolError(Exception):
    """An error to return to the client as an MCP tool error"""
    pass


def _string_arg(args, name):
    """Return a string argument, or raise a ToolError if it has another type"""
    value = args.get(name)
    if value is not None and not isinstance(value, str):
        raise ToolError('{} must be a string'.format(name))
    return value


def _int_arg(args, name):
    """Return an integer argument, or raise a ToolError if it is not an integer"""
    try:
        return int(args[name])
    except (TypeError, ValueError):
        raise ToolError('{} must be an integer'.format(name))


def _iso(timestamp):
    if not timestamp:
        return None
    return datetime.fromtimestamp(timestamp).isoformat()


def _job_row(job, usernames):
    try:
        tres = job.parse_tres_req()
    except (ValueError, KeyError):
        tres = {}
    return {
        'job_id': job.id_job,
        'job_name': job.job_name,
        'account': job.account,
        'username': usernames.get(job.id_user),
        'state': job.status(),
        'time_submit': _iso(job.time_submit),
        'time_start': _iso(job.time_start),
        'time_end': _iso(job.time_end),
        'timelimit_minutes': job.timelimit,
        'used_time_seconds': job.used_time(),
        'nodes': job.nodes(),
        'nodes_alloc': job.nodes_alloc,
        'cores_allocated': tres.get('total_cores'),
        'memory_allocated_bytes': tres.get('total_mem'),
        'gpus': job.gpu_count(),
        'gpu_type': job.gpu_type(),
    }


def _usernames(jobs):
    return {job.id_user: uid_to_username(job.id_user) for job in jobs}


def _can_view(user, username):
    """Return True if the user can see the jobs of username, like the user_or_staff decorator"""
    if user.is_staff:
        return True
    return user.get_username().split('@')[0] == username


def _check_user(user, username):
    if not _can_view(user, username):
        raise ToolError('You can only see the jobs of your own account. Only a staff user can see the jobs of another user.')


def _check_staff(user):
    if not user.is_staff:
        raise ToolError('Only a staff user can use this tool.')


def tool_list_jobs(user, args):
    """List the jobs of a user or of an account"""
    queryset = JobTable.objects.all().order_by('-time_start')

    state = _string_arg(args, 'state')
    if state:
        status_ints = []
        for item in state.split(','):
            for value, label in JobTable.state.field.get_choices():
                if item.strip() == label:
                    status_ints.append(value)
        if not status_ints:
            raise ToolError('Unknown job state: {}. The valid states are: PENDING, RUNNING, SUSPENDED, COMPLETE, CANCELED, FAILED, TIMEOUT, NODE_FAIL, PREEMPTED, BOOT_FAIL, END, OOM.'.format(state))
        queryset = queryset.filter(state__in=status_ints)

    account = _string_arg(args, 'account')
    if account:
        assocs = [assoc.id_assoc for assoc in AssocTable.objects.filter(acct=account)]
        if not user.is_staff:
            is_member = any(alloc['name'] == account for alloc in compute_allocations_by_user(user.get_username()))
            if not is_member:
                raise ToolError('You are not a member of the account {}'.format(account))
        queryset = queryset.filter(id_assoc__in=assocs)

    username = _string_arg(args, 'username')
    if user.is_staff:
        if username:
            queryset = queryset.filter(id_user=username_to_uid(username))
    else:
        if username and username != user.get_username().split('@')[0]:
            raise ToolError('You can only list the jobs of your own account. Only a staff user can list the jobs of another user.')
        queryset = queryset.filter(id_user=username_to_uid(user.get_username()))

    try:
        limit = int(args.get('limit', 100))
    except (TypeError, ValueError):
        raise ToolError('limit must be an integer')
    limit = max(1, min(limit, 500))

    jobs = list(queryset[:limit])
    usernames = _usernames(jobs)
    return {
        'count': len(jobs),
        'jobs': [_job_row(job, usernames) for job in jobs],
    }


def tool_job_details(user, args):
    """Return the statistics and the recommendations of a job"""
    username = _string_arg(args, 'username')
    job_id = _string_arg(args, 'job_id')
    if not username or not job_id:
        raise ToolError('username and job_id are both required')
    _check_user(user, username)
    try:
        context = jobstats_views.context_job_info(None, username, job_id)
    except (Http404, ObjectDoesNotExist):
        raise ToolError('Job {} not found for the user {}'.format(job_id, username))

    if context['multiple_jobs']:
        ids = ', '.join(str(job.id_job) for job in context['jobs'])
        raise ToolError('The job ID {} matches multiple jobs ({}). Use a single job ID.'.format(job_id, ids))

    job = context['job']
    try:
        tres_req = job.parse_tres_req()
    except (ValueError, KeyError):
        tres_req = {}

    dependencies = [{'type': dep['type'], 'job_id': dep['job'].id_job} for dep in job.dependencies()]
    depends_on_this = [{'type': dep['type'], 'job_id': dep['job'].id_job} for dep in job.depends_on_this()]

    details = {
        'job_id': job.id_job,
        'job_name': job.job_name,
        'account': job.account,
        'username': username,
        'state': job.status(),
        'time_submit': _iso(job.time_submit),
        'time_start': _iso(job.time_start),
        'time_end': _iso(job.time_end),
        'timelimit_minutes': job.timelimit,
        'used_time_seconds': job.used_time(),
        'nodes': job.nodes(),
        'nodes_alloc': job.nodes_alloc,
        'cores_allocated': tres_req.get('total_cores'),
        'memory_allocated_bytes': tres_req.get('total_mem'),
        'gpus': job.gpu_count(),
        'gpu_type': job.gpu_type(),
        'dependencies': dependencies,
        'depends_on_this': depends_on_this,
    }
    if 'slurm_exporter' in settings.EXPORTER_INSTALLED:
        details['priority'] = jobstats_views.job_priority(job)

    comments_context = {
        'dependencies': dependencies,
        'depends_on_this': depends_on_this,
        'tres_req': tres_req,
        'total_mem': tres_req.get('total_mem', 0) * 1024 * 1024,
    }
    if job.time_start_dt() is not None:
        metrics = jobstats_views.job_metrics(job)
        comments_context.update(metrics)
        details['metrics'] = metrics
        job_script, loaded_modules = jobstats_views.job_script_info(job)
        details['job_script'] = job_script.submit_script if job_script else None
        details['loaded_modules'] = [str(module) for module in loaded_modules] if loaded_modules else None
        details['applications'] = jobstats_views.job_applications(job)
        details['cost'] = jobstats_views.job_cost(job)

    details['comments'] = [
        {
            'comment': comment.comment,
            'severity': comment.severity,
            'url': comment.url,
            'graph_ids': comment.graph_ids,
        }
        for comment in jobstats_views.job_comments(job, comments_context)
    ]
    return details


# The metrics that need the lustre exporter: the portal pages hide the
# matching graphs when the exporter is not installed
LUSTRE_METRICS = ['lustre_mdt', 'lustre_ost']


def _available_metrics(graphs):
    if 'lustre_exporter' in settings.EXPORTER_INSTALLED:
        return list(graphs)
    return [metric for metric in graphs if metric not in LUSTRE_METRICS]


def tool_job_timeseries(user, args):
    """Return the time series of a metric of a job"""
    username = _string_arg(args, 'username')
    job_id = _string_arg(args, 'job_id')
    metric = _string_arg(args, 'metric')
    if not username or not job_id or not metric:
        raise ToolError('username, job_id and metric are all required')
    metrics = _available_metrics(GRAPHS)
    if metric not in metrics:
        raise ToolError('Unknown metric {}. The available metrics are: {}.'.format(metric, ', '.join(sorted(metrics))))
    _check_user(user, username)

    get_params = {}
    if args.get('start') is not None:
        get_params['start'] = str(_int_arg(args, 'start'))
    if args.get('end') is not None:
        get_params['end'] = str(_int_arg(args, 'end'))

    request = _McpRequest(user, get_params)
    try:
        # The graph views are wrapped by the user_or_staff decorator,
        # that reads the username from the keyword arguments
        response = GRAPHS[metric](request, username=username, job_id=job_id)
    except Http404:
        raise ToolError('Job {} not found for the user {}'.format(job_id, username))
    except ObjectDoesNotExist:
        raise ToolError('Unknown user {}'.format(username))
    if isinstance(response, JsonResponse):
        return json.loads(response.content)
    raise ToolError('Access to the job {} is forbidden'.format(job_id))


def tool_user_summary(user, args):
    """Return the current usage of a user on the cluster"""
    username = _string_arg(args, 'username')
    if username is None:
        username = user.get_username().split('@')[0]
    _check_user(user, username)

    uid = username_to_uid(username)
    running_jobs = list(JobTable.objects.filter(id_user=uid, state=1).order_by('-time_submit'))
    usernames = _usernames(running_jobs)

    summary = {'username': username}
    summary.update(jobstats_views.user_usage_stats(username))
    summary['running_jobs'] = [_job_row(job, usernames) for job in running_jobs]
    return summary


def tool_user_timeseries(user, args):
    """Return the time series of a metric of a user"""
    username = _string_arg(args, 'username')
    if username is None:
        username = user.get_username().split('@')[0]
    metric = _string_arg(args, 'metric')
    if not metric:
        raise ToolError('metric is required')
    metrics = _available_metrics(USER_GRAPHS)
    if metric not in metrics:
        raise ToolError('Unknown metric {}. The available metrics are: {}.'.format(metric, ', '.join(sorted(metrics))))
    _check_user(user, username)

    get_params = {}
    if args.get('start') is not None:
        get_params['start'] = str(_int_arg(args, 'start'))
    if args.get('end') is not None:
        get_params['end'] = str(_int_arg(args, 'end'))

    request = _McpRequest(user, get_params)
    # The graph views are wrapped by the user_or_staff decorator,
    # that reads the username from the keyword arguments
    response = USER_GRAPHS[metric](request, username=username)
    if not isinstance(response, JsonResponse):
        raise ToolError('Access to the data of the user {} is forbidden'.format(username))
    return json.loads(response.content)


def tool_top_compute(user, args):
    """Return the top users of the cluster by allocated cores"""
    _check_staff(user)
    return {'cpu_users': top_views.compute_stats()}


def tool_top_gpucompute(user, args):
    """Return the top users of the cluster by allocated GPUs"""
    _check_staff(user)
    return {'gpu_users': top_views.gpucompute_stats()}


def tool_top_largemem(user, args):
    """Return the running jobs of a large partition, with their usage"""
    _check_staff(user)
    return {'jobs': top_views.largemem_stats()}


def tool_top_lustre(user, args):
    """Return the top users of a Lustre filesystem"""
    _check_staff(user)
    if 'lustre_exporter' not in settings.EXPORTER_INSTALLED:
        raise ToolError('The Lustre exporter is not installed on this cluster.')
    fs = _string_arg(args, 'fs')
    if not fs:
        raise ToolError('fs is required')
    if fs not in settings.LUSTRE_FS_NAMES:
        raise ToolError('Unknown filesystem {}. The available filesystems are: {}.'.format(fs, ', '.join(settings.LUSTRE_FS_NAMES)))

    request = _McpRequest(user, {})
    # The graph views are wrapped by the staff decorator
    response_mdt = top_views.graph_lustre_mdt(request, fs)
    response_ost = top_views.graph_lustre_ost(request, fs)
    if not isinstance(response_mdt, JsonResponse) or not isinstance(response_ost, JsonResponse):
        raise ToolError('Access to the data of the filesystem {} is forbidden'.format(fs))
    return {
        'fs': fs,
        'mdt': json.loads(response_mdt.content),
        'ost': json.loads(response_ost.content),
    }


TOOLS = [
    types.Tool(
        name='list_jobs',
        description='List the Slurm jobs of a user or of an account, with their state, times, nodes, allocated cores, memory and GPUs. A regular user can only see their own jobs (and the jobs of the accounts they are member of). A staff user can see the jobs of any user.',
        inputSchema={
            'type': 'object',
            'properties': {
                'username': {'type': 'string', 'description': 'The username to list the jobs of. Only a staff user can list the jobs of another user.'},
                'account': {'type': 'string', 'description': 'Filter the jobs by a Slurm account name.'},
                'state': {'type': 'string', 'description': 'Comma-separated list of job states to keep: PENDING, RUNNING, SUSPENDED, COMPLETE, CANCELED, FAILED, TIMEOUT, NODE_FAIL, PREEMPTED, BOOT_FAIL, END, OOM.'},
                'limit': {'type': 'integer', 'description': 'The maximum number of jobs to return, newest first. The default is 100, the maximum is 500.'},
            },
        },
    ),
    types.Tool(
        name='job_details',
        description='Return the statistics of a Slurm job: state, times, nodes, allocated resources, CPU/memory/GPU usage, energy cost, applications and a list of comments with recommendations (like the job page of the portal).',
        inputSchema={
            'type': 'object',
            'properties': {
                'username': {'type': 'string', 'description': 'The username that owns the job.'},
                'job_id': {'type': 'string', 'description': 'The Slurm job ID, as a string.'},
            },
            'required': ['username', 'job_id'],
        },
    ),
    types.Tool(
        name='job_timeseries',
        description='Return the time series of a metric of a Slurm job, as the data of the graph of the job page of the portal.',
        inputSchema={
            'type': 'object',
            'properties': {
                'username': {'type': 'string', 'description': 'The username that owns the job.'},
                'job_id': {'type': 'string', 'description': 'The Slurm job ID, as a string.'},
                'metric': {'type': 'string', 'description': 'The metric to return. One of: cpu, mem, thread, lustre_mdt, lustre_ost, gpu_utilization, gpu_memory_utilization, gpu_memory, gpu_power, gpu_pcie, gpu_nvlink, ethernet_bdw, infiniband_bdw, disk_iops, disk_bdw, disk_used, mem_bdw, l2_rate, l3_rate, cpu_interconnect, ipc, power.'},
                'start': {'type': 'integer', 'description': 'The beginning of the window, as a UNIX timestamp. The default is the start of the job.'},
                'end': {'type': 'integer', 'description': 'The end of the window, as a UNIX timestamp. The default is the end of the job.'},
            },
            'required': ['username', 'job_id', 'metric'],
        },
    ),
    types.Tool(
        name='user_summary',
        description='Return the current usage of a user on the cluster: the CPU, memory and GPU usage of the last hour and the running jobs with their allocation. A regular user can only see their own usage.',
        inputSchema={
            'type': 'object',
            'properties': {
                'username': {'type': 'string', 'description': 'The username to query. The default is the user of the API token. Only a staff user can query another user.'},
            },
        },
    ),
    types.Tool(
        name='user_timeseries',
        description='Return the time series of a metric of a user on the cluster, as the data of the graphs of the user page of the portal.',
        inputSchema={
            'type': 'object',
            'properties': {
                'username': {'type': 'string', 'description': 'The username to query. The default is the user of the API token. Only a staff user can query another user.'},
                'metric': {'type': 'string', 'description': 'The metric to return. One of: cpu, mem, lustre_mdt, lustre_ost, gpu_utilization, gpu_power.'},
                'start': {'type': 'integer', 'description': 'The beginning of the window, as a UNIX timestamp. The default is 7 days ago.'},
                'end': {'type': 'integer', 'description': 'The end of the window, as a UNIX timestamp. The default is now.'},
            },
            'required': ['metric'],
        },
    ),
    types.Tool(
        name='top_compute',
        description='Return the top users and accounts of the cluster by allocated cores, with the used cores and memory, the usage ratios and the waste flags (like the top compute page of the portal). Only a staff user can use this tool.',
        inputSchema={
            'type': 'object',
            'properties': {},
        },
    ),
    types.Tool(
        name='top_gpucompute',
        description='Return the top users and accounts of the cluster by allocated GPUs, with the GPU utilization, the used cores and memory, the usage ratios and the waste flags (like the top GPU compute page of the portal). Only a staff user can use this tool.',
        inputSchema={
            'type': 'object',
            'properties': {},
        },
    ),
    types.Tool(
        name='top_largemem',
        description='Return the running jobs of the large partitions, with the used cores and memory, the usage ratios and the waste flags (like the top large memory page of the portal). Only a staff user can use this tool.',
        inputSchema={
            'type': 'object',
            'properties': {},
        },
    ),
]

# The tools that are only available to a staff user: they are not
# listed to a regular user
STAFF_TOOLS = ['top_compute', 'top_gpucompute', 'top_largemem']


def _tools(user):
    tools = []
    for tool in TOOLS:
        if tool.name in ('job_timeseries', 'user_timeseries'):
            # The list of metrics depends on the installed exporters:
            # the lustre metrics are not advertised when the lustre
            # exporter is not installed
            graphs = GRAPHS if tool.name == 'job_timeseries' else USER_GRAPHS
            schema = dict(tool.input_schema)
            properties = dict(schema['properties'])
            metric = dict(properties['metric'])
            metric['description'] = 'The metric to return. One of: {}.'.format(', '.join(sorted(_available_metrics(graphs))))
            properties['metric'] = metric
            schema['properties'] = properties
            tool = types.Tool(name=tool.name, description=tool.description, inputSchema=schema)
        if tool.name in STAFF_TOOLS and not user.is_staff:
            continue
        tools.append(tool)
    if user.is_staff and 'lustre_exporter' in settings.EXPORTER_INSTALLED:
        # The top_lustre tool is only exposed when the lustre exporter is
        # installed. It is built here, at import time, only when the exporter is
        # installed: LUSTRE_FS_NAMES is not set on a cluster without Lustre.
        TOP_LUSTRE_TOOL = types.Tool(
            name='top_lustre',
            description='Return the top users of a Lustre filesystem: the metadata IOPS and the read and write bandwidth of the last 24 hours (like the top Lustre page of the portal). Only a staff user can use this tool.',
            inputSchema={
                'type': 'object',
                'properties': {
                    'fs': {'type': 'string', 'description': 'The name of the Lustre filesystem. One of: {}.'.format(', '.join(settings.LUSTRE_FS_NAMES))},
                },
                'required': ['fs'],
            },
        )
        tools.append(TOP_LUSTRE_TOOL)
    return tools


TOOLS_BY_NAME = {
    'list_jobs': tool_list_jobs,
    'job_details': tool_job_details,
    'job_timeseries': tool_job_timeseries,
    'user_summary': tool_user_summary,
    'user_timeseries': tool_user_timeseries,
    'top_compute': tool_top_compute,
    'top_gpucompute': tool_top_gpucompute,
    'top_largemem': tool_top_largemem,
    'top_lustre': tool_top_lustre,
}

GRAPHS = {
    'cpu': jobstats_views.graph_cpu,
    'mem': jobstats_views.graph_mem,
    'thread': jobstats_views.graph_thread,
    'lustre_mdt': jobstats_views.graph_lustre_mdt,
    'lustre_ost': jobstats_views.graph_lustre_ost,
    'gpu_utilization': jobstats_views.graph_gpu_utilization,
    'gpu_memory_utilization': jobstats_views.graph_gpu_memory_utilization,
    'gpu_memory': jobstats_views.graph_gpu_memory,
    'gpu_power': jobstats_views.graph_gpu_power,
    'gpu_pcie': jobstats_views.graph_gpu_pcie,
    'gpu_nvlink': jobstats_views.graph_gpu_nvlink,
    'ethernet_bdw': jobstats_views.graph_ethernet_bdw,
    'infiniband_bdw': jobstats_views.graph_infiniband_bdw,
    'disk_iops': jobstats_views.graph_disk_iops,
    'disk_bdw': jobstats_views.graph_disk_bdw,
    'disk_used': jobstats_views.graph_disk_used,
    'mem_bdw': jobstats_views.graph_mem_bdw,
    'l2_rate': jobstats_views.graph_l2_rate,
    'l3_rate': jobstats_views.graph_l3_rate,
    'cpu_interconnect': jobstats_views.graph_cpu_interconnect,
    'ipc': jobstats_views.graph_ipc,
    'power': jobstats_views.graph_power,
}

USER_GRAPHS = {
    'cpu': jobstats_views.graph_cpu_user,
    'mem': jobstats_views.graph_mem_user,
    'lustre_mdt': jobstats_views.graph_lustre_mdt_user,
    'lustre_ost': jobstats_views.graph_lustre_ost_user,
    'gpu_utilization': jobstats_views.graph_gpu_utilization_user,
    'gpu_power': jobstats_views.graph_gpu_power_user,
}


class _McpRequest:
    """A minimal Django request shim to call the graph views of jobstats"""

    def __init__(self, user, get_params):
        self.user = user
        self.GET = get_params
        self.method = 'GET'


# The token authentication of the REST API, reused here: the key is
# matched against its hash, and the tokens that are expired or belong to
# a deactivated user are rejected, like on the REST API
_token_authentication = KnoxTokenAuthentication()


def _authenticate(request):
    """Return the user of the request from the Authorization: Token header, or None"""
    auth_header = request.headers.get('Authorization', '')
    if not auth_header.startswith('Token '):
        return None
    key = auth_header[len('Token '):].strip()
    if not key:
        return None
    try:
        user, token = _token_authentication.authenticate_credentials(key.encode('utf-8'))
    except drf_exceptions.AuthenticationFailed:
        return None
    touch_last_used(token)
    return user


def _jsonrpc_body(rpc_id, result=None, error_code=None, error_message=None):
    body = {'jsonrpc': '2.0', 'id': rpc_id}
    if error_code is not None:
        body['error'] = {'code': error_code, 'message': error_message}
    else:
        body['result'] = result
    return body


def _handle_payload(user, payload):
    """Handle one JSON-RPC request. Return the (status_code, body) to send."""
    method = payload.get('method')
    rpc_id = payload.get('id')

    # A notification (no id), for example notifications/initialized
    if 'id' not in payload:
        return (202, None)

    if method == 'ping':
        return (200, _jsonrpc_body(rpc_id, result={}))

    if method == 'initialize':
        params = payload.get('params')
        protocol_version = params.get('protocolVersion') if isinstance(params, dict) else None
        if protocol_version not in SUPPORTED_PROTOCOL_VERSIONS:
            protocol_version = types.DEFAULT_NEGOTIATED_VERSION
        result = types.InitializeResult(
            protocolVersion=protocol_version,
            capabilities=types.ServerCapabilities(tools={}),
            serverInfo=types.Implementation(name='userportal', version='1.0.0'),
            instructions='Tools to query the Slurm job statistics of the user portal: list the jobs of a user or of an account, get the statistics of a job, get the time series of a metric of a job, get the current usage of a user, and get the time series of a metric of a user. A staff user can also get the top usage of the cluster (cores, GPUs, large partitions and Lustre filesystems).',
        )
        return (200, _jsonrpc_body(rpc_id, result=result.model_dump(by_alias=True, exclude_none=True)))

    if method == 'tools/list':
        return (200, _jsonrpc_body(rpc_id, result={
            'tools': [tool.model_dump(by_alias=True, exclude_none=True) for tool in _tools(user)],
        }))

    if method == 'tools/call':
        params = payload.get('params')
        if params is not None and not isinstance(params, dict):
            return (200, _jsonrpc_body(rpc_id, error_code=-32602, error_message='Invalid params'))
        params = params or {}
        name = params.get('name')
        if not isinstance(name, str):
            return (200, _jsonrpc_body(rpc_id, error_code=-32602, error_message='Invalid tool name'))
        if name not in TOOLS_BY_NAME:
            return (200, _jsonrpc_body(rpc_id, error_code=-32602, error_message='Unknown tool: {}'.format(name)))
        arguments = params.get('arguments')
        if arguments is not None and not isinstance(arguments, dict):
            return (200, _jsonrpc_body(rpc_id, error_code=-32602, error_message='Invalid arguments'))
        arguments = arguments or {}
        try:
            data = TOOLS_BY_NAME[name](user, arguments)
        except ToolError as e:
            return (200, _jsonrpc_body(rpc_id, result=types.CallToolResult(
                content=[types.TextContent(type='text', text=str(e))],
                isError=True,
            ).model_dump(by_alias=True, exclude_none=True)))
        except (ObjectDoesNotExist, ValueError) as e:
            return (200, _jsonrpc_body(rpc_id, result=types.CallToolResult(
                content=[types.TextContent(type='text', text=str(e) or 'Invalid argument')],
                isError=True,
            ).model_dump(by_alias=True, exclude_none=True)))
        except PrometheusUnavailable:
            # A transport level 503 (the middleware) would hide the
            # message from the client, so answer a tool error instead
            return (200, _jsonrpc_body(rpc_id, result=types.CallToolResult(
                content=[types.TextContent(type='text',
                                           text='Metrics are temporarily unavailable. Try again in about 30 seconds.')],
                isError=True,
            ).model_dump(by_alias=True, exclude_none=True)))
        return (200, _jsonrpc_body(rpc_id, result=types.CallToolResult(
            content=[types.TextContent(type='text', text=json.dumps(data, indent=2, default=str))],
        ).model_dump(by_alias=True, exclude_none=True)))

    return (200, _jsonrpc_body(rpc_id, error_code=-32601, error_message='Method not found: {}'.format(method)))


@csrf_exempt
def mcp_view(request):
    """The MCP endpoint, at POST /mcp"""
    if request.method != 'POST':
        return HttpResponse('Method not allowed', status=405, content_type='text/plain')

    # Read at most MAX_BODY_SIZE + 1 bytes so that an oversized body is
    # rejected before it is fully loaded in memory
    body = request.read(MAX_BODY_SIZE + 1)
    if len(body) > MAX_BODY_SIZE:
        return _json_response(_jsonrpc_body(None, error_code=-32000, error_message='Request body too large'), status=413)

    user = _authenticate(request)
    if user is None:
        return _unauthorized()

    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _json_response(_jsonrpc_body(None, error_code=-32700, error_message='Parse error'))

    if isinstance(payload, list):
        if len(payload) > MAX_BATCH_SIZE:
            return _json_response(_jsonrpc_body(
                None,
                error_code=-32600,
                error_message='A batch of {} requests is too large. The maximum is {}.'.format(len(payload), MAX_BATCH_SIZE)))
        # A batch of requests
        responses = []
        for p in payload:
            if isinstance(p, dict):
                status, body = _handle_payload(user, p)
                if body is not None:
                    responses.append(body)
        return _json_response(responses, safe=False)

    if not isinstance(payload, dict):
        return _json_response(_jsonrpc_body(None, error_code=-32600, error_message='Invalid request'))

    status, body = _handle_payload(user, payload)
    if body is None:
        # A notification
        return HttpResponse(status=status, content='')
    return _json_response(body, status=status)


def _json_response(body, status=200, safe=True):
    return JsonResponse(body, status=status, safe=safe)


def _unauthorized():
    response = _json_response(_jsonrpc_body(
        None,
        error_code=-32001,
        error_message='Unauthorized. Authenticate with an API token in the header: Authorization: Token <token>',
    ), status=401)
    # Name the actual auth scheme: a client that is not looking for Bearer
    # (OAuth) tokens sees this and stops trying to start an OAuth flow
    response['WWW-Authenticate'] = 'Token'
    return response

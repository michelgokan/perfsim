"""Tests for ``Settings.cfs_bandwidth_control``: a CPU limit enforced as a quota per period.

One service with one thread per request, alone on one core. The Linux kernel lets a container with a CPU limit of
L millicores use L/1000 x 100 ms of CPU time in every 100 ms period: it runs at the full speed of its core until
that quota is used up, and then gets no CPU until the next period starts. A request that needs 50 ms of CPU under a
limit of 300 millicores therefore runs for 30 ms, waits for 70 ms and runs for another 20 ms: 120 ms in all, if it
arrives when a period starts. Without the setting, PerfSim slows the thread down to 30% of the core for its whole
life, which gives 50 / 0.3 = 166.7 ms.

One convention of PerfSim shows in the numbers below: a thread that has a core to itself does 1.024 seconds of work
per second (1024 shares against 1000 millicores, see ``ReplicaThread``). The tests keep to it, so "20 ms of CPU at
full speed" takes 20 / 1.024 ms.
"""
import contextlib
import io

import pytest

from perfsim import SimulationScenarioManager
from perfsim.environment.settings import Settings

CLOCK_HZ = 2_000_000_000
MS = 1_000_000  # nanoseconds
FULL = 1.024    # work per second of a thread that has a core to itself (PerfSim's convention)


def _config(cpu_ms_per_request: float, limit_millicores: int, parallel_users: int, cores: int = 1) -> dict:
    endpoint = {"instructions": [int(cpu_ms_per_request / 1000 * CLOCK_HZ)], "avg_cpi": [1.0], "avg_cpu_usage": [1],
                "memory_accesses": [0], "single_core_isolated_cache_misses": [0],
                "single_core_isolated_cache_refs": [1], "avg_cache_miss_penalty": [0], "avg_blkio_rw": [0],
                "request_timeout": -1}
    return {
        "prototypes": {
            "microservices": {"s1": {"work": endpoint}},
            "hosts": {"node": {"cores_count": cores, "cpu_clock_rate": CLOCK_HZ, "ram_speed": 2675787694,
                               "memory_capacity": 16, "storage_speed": 10695000, "storage_capacity": 100,
                               "network_bandwidth": 117300000}},
            "routers": {"r": {"latency": 0, "bandwidth": 1250000000, "ports_count": 8}},
            "links": {"l": {"latency": 0}},
            "traffics": {"t": {"arrival_interval_ns": 1_000_000_000, "parallel_user": parallel_users,
                               "duration": 1}}},
        "equipments": {"hosts": {"h1": "node"}, "routers": {"rho1": "r"}},
        "topologies": {"tau": {"nodes": {"rho1": {"type": "router", "name": "rho1"},
                                         "h1": {"type": "host", "name": "h1"}},
                               "edges": {"l1": {"link_type": "l", "connection": ["rho1", "h1"]},
                                         "l2": {"link_type": "l", "connection": ["h1", "rho1"]}},
                               "egress_err": 0.0, "ingress_err": 0.0}},
        "service_chains": {"chain": {"nodes": {"n1": {"microservice": "s1", "endpoint": "work"}}, "edges": {}}},
        # CPU request = CPU limit, as in a pod of the "guaranteed" class
        "resource_allocation_scenarios": {"ras": {"cpu_requests": limit_millicores, "cpu_limits": limit_millicores,
                                                  "memory_capacity": 0, "ingress_bw": "", "egress_bw": "",
                                                  "ingress_latency": 0, "egress_latency": 0, "blkio_capacity": 0}},
        "placement_algorithms": {"1": {"classpath": "perfsim.placement.least_fit", "algorithm_class": "LeastFit",
                                       "options": {"w_cpu": 100, "w_mem": 100, "w_ingress": 100, "w_egress": 100,
                                                   "w_blkio": 0}}},
        "affinity_rulesets": {},
        "storage_driver": {"driver_class": "FileStorageDriver", "classpath": "perfsim.drivers.file_storage_driver",
                           "params": {"name": "f", "base_dir": "/tmp/perfsim-results/"}},
        "simulation_scenarios": {"x": {"name": "x",
                                       "traffic_scenario": {"name": "t",
                                                            "service_chains": {"chain": {"traffic_type": "t"}}},
                                       "scaling_scenarios": [{"microservice": {
                                           "s1": {"replica_count": 1, "resource_allocation_scenario": "ras"}}}],
                                       "affinity_scenarios": [], "placement_algorithm": "1", "topology": "tau",
                                       "network_timeout": -1,
                                       "debug": {"debug_level": 0, "log_cpu_events": False,
                                                 "log_timeline": False}}}}


def _latencies_ns(cpu_ms_per_request: float, limit_millicores: int, parallel_users: int = 1, cores: int = 1) -> list:
    """Latencies of ``parallel_users`` requests that all arrive at time 0."""
    with contextlib.redirect_stdout(io.StringIO()):
        manager = SimulationScenarioManager.from_config(
            conf=_config(cpu_ms_per_request, limit_millicores, parallel_users, cores))
        manager.simulations_dict["x"].load_generator.execute_traffic()
        result = manager.get_all_latencies()["simulation_scenarios"]["x"]["service_chains"]["chain"]
    return [latency for per_request in result["latencies"]["iterations"].values() for latency in per_request.values()]


@pytest.fixture
def quota():
    """Switch the quota on for one test and restore the settings afterwards."""
    before = (Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns)
    Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns = True, 100 * MS, 0
    yield Settings
    Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns = before


def test_without_the_setting_a_limit_slows_the_thread_down_all_the_time():
    assert Settings.cfs_bandwidth_control is False
    assert _latencies_ns(50, 300) == [pytest.approx(50 * MS / (0.3 * FULL), rel=1e-6)]


def test_a_request_that_fits_into_the_quota_runs_at_full_speed(quota):
    assert _latencies_ns(20, 300) == [pytest.approx(20 * MS / FULL, rel=1e-6)]


def test_a_request_that_uses_up_the_quota_waits_for_the_next_period(quota):
    # 30 ms of CPU, throttled until 100 ms, then the last 20 ms
    assert _latencies_ns(50, 300) == [pytest.approx((100 + 20 / FULL) * MS, rel=1e-6)]
    # 25 ms in each of four periods, then the last 10 ms in the fifth
    assert _latencies_ns(110, 250) == [pytest.approx((400 + 10 / FULL) * MS, rel=1e-6)]


def test_the_phase_of_the_periods_matters(quota):
    quota.cfs_bandwidth_phase_ns = 80 * MS      # the first period ends 80 ms after the request arrives
    assert _latencies_ns(50, 300) == [pytest.approx((80 + 20 / FULL) * MS, rel=1e-6)]
    # 10 ms of running (10.24 ms of CPU), then a fresh quota: 30 ms of CPU more, a wait until 110 ms, and the rest
    quota.cfs_bandwidth_phase_ns = 10 * MS
    assert _latencies_ns(50, 300) == [pytest.approx((110 + (50 - 10 * FULL - 30) / FULL) * MS, rel=1e-6)]


def test_requests_that_overlap_share_one_quota(quota):
    # Two requests of 40 ms of CPU each arrive together; the limit is 500 millicores (50 ms of CPU per period).
    # They share the core, so each has had 25 ms of CPU when the quota is used up. From 100 ms on they share the
    # core again and each needs its last 15 ms at half speed.
    latencies = _latencies_ns(40, 500, parallel_users=2)
    assert latencies == [pytest.approx((100 + 15 / (FULL / 2)) * MS, rel=1e-6)] * 2


def test_a_limit_of_more_than_one_core_is_a_quota_for_threads_on_several_cores(quota):
    # Two requests of 100 ms of CPU each arrive together on a host with two cores; the limit is 1500 millicores
    # (150 ms of CPU per period). Each request has a core to itself, so each has had 75 ms of CPU when the quota is
    # used up. From 100 ms on each needs its last 25 ms at full speed.
    latencies = _latencies_ns(100, 1500, parallel_users=2, cores=2)
    assert latencies == [pytest.approx((100 + 25 / FULL) * MS, rel=1e-6)] * 2


def test_without_the_setting_a_limit_of_more_than_one_core_does_not_slow_a_single_thread_down():
    # One thread cannot use more than its core, so a limit of 1500 millicores leaves it at full speed.
    assert Settings.cfs_bandwidth_control is False
    assert _latencies_ns(50, 1500, cores=2) == [pytest.approx(50 * MS / FULL, rel=1e-6)]

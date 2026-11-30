"""Tests for observed workloads: a traffic that replays measured arrival times and measured work per request.

A synthetic traffic sends requests at a constant rate and every request does the work that the endpoint function
defines. An observed traffic gives the arrival time of every request (``arrival_times_ns``) and, per request, a
factor on that work (``demand_factors``), so that a workload recorded on a real system can be simulated as it was.

One service with one thread per request, alone on one core, no CPU limit unless a test says so. As in the tests of
the CPU quota, a thread that has a core to itself does 1.024 seconds of work per second (PerfSim's convention), so
"100 ms of CPU" takes 100 / 1.024 ms.
"""
import contextlib
import io

import pytest

from perfsim import SimulationScenarioManager, TrafficPrototype
from perfsim.environment.settings import Settings

CLOCK_HZ = 2_000_000_000
MS = 1_000_000  # nanoseconds
FULL = 1.024    # work per second of a thread that has a core to itself (PerfSim's convention)


def _config(traffic: dict, cpu_ms_per_request: float = 100, limit_millicores: int = 1000) -> dict:
    endpoint = {"instructions": [int(cpu_ms_per_request / 1000 * CLOCK_HZ)], "avg_cpi": [1.0], "avg_cpu_usage": [1],
                "memory_accesses": [0], "single_core_isolated_cache_misses": [0],
                "single_core_isolated_cache_refs": [1], "avg_cache_miss_penalty": [0], "avg_blkio_rw": [0],
                "request_timeout": -1}
    return {
        "prototypes": {
            "microservices": {"s1": {"work": endpoint}},
            "hosts": {"node": {"cores_count": 1, "cpu_clock_rate": CLOCK_HZ, "ram_speed": 2675787694,
                               "memory_capacity": 16, "storage_speed": 10695000, "storage_capacity": 100,
                               "network_bandwidth": 117300000}},
            "routers": {"r": {"latency": 0, "bandwidth": 1250000000, "ports_count": 8}},
            "links": {"l": {"latency": 0}},
            "traffics": {"t": traffic}},
        "equipments": {"hosts": {"h1": "node"}, "routers": {"rho1": "r"}},
        "topologies": {"tau": {"nodes": {"rho1": {"type": "router", "name": "rho1"},
                                         "h1": {"type": "host", "name": "h1"}},
                               "edges": {"l1": {"link_type": "l", "connection": ["rho1", "h1"]},
                                         "l2": {"link_type": "l", "connection": ["h1", "rho1"]}},
                               "egress_err": 0.0, "ingress_err": 0.0}},
        "service_chains": {"chain": {"nodes": {"n1": {"microservice": "s1", "endpoint": "work"}}, "edges": {}}},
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


def _run(traffic: dict, **kwargs) -> dict:
    """Arrival times and latencies (ns) of the simulated requests, in the order of arrival."""
    with contextlib.redirect_stdout(io.StringIO()):
        manager = SimulationScenarioManager.from_config(conf=_config(traffic, **kwargs))
        manager.simulations_dict["x"].load_generator.execute_traffic()
        result = manager.get_all_latencies()["simulation_scenarios"]["x"]["service_chains"]["chain"]
    flat = lambda table: [v for per_arrival in table["iterations"].values() for v in per_arrival.values()]
    return {"arrivals": flat(result["arrival_times"]), "latencies": flat(result["latencies"])}


def test_a_synthetic_traffic_is_unchanged():
    # two requests per second for one second, 100 ms of CPU each: neither waits for the other
    result = _run({"arrival_interval_ns": 500 * MS, "parallel_user": 1, "duration": 1})
    assert result["arrivals"] == [0, 500 * MS]
    assert result["latencies"] == [pytest.approx(100 * MS / FULL, rel=1e-6)] * 2


def test_the_observed_inputs_are_optional():
    """A traffic that gives neither input is a synthetic traffic, defined and checked as it always was."""
    synthetic = TrafficPrototype(name="t", arrival_interval_ns=500 * MS, duration=1, parallel_user=1)
    assert not synthetic.is_observed and not synthetic.has_demand_factors
    assert synthetic.arrival_table == [0, 500 * MS] and synthetic.demand_factor(iteration_id=1) == 1.0
    from_config = TrafficPrototype.from_config({"t": {"arrival_interval_ns": 500 * MS, "parallel_user": 1,
                                                      "duration": 1}})["t"]
    assert from_config.arrival_table == [0, 500 * MS] and not from_config.is_observed
    # a synthetic traffic still needs its three keys; leaving one out is an error, not a silent default
    for missing in ("arrival_interval_ns", "duration", "parallel_user"):
        incomplete = {"arrival_interval_ns": 500 * MS, "parallel_user": 1, "duration": 1}
        del incomplete[missing]
        with pytest.raises(KeyError):
            TrafficPrototype.from_config({"t": incomplete})


def test_without_demand_factors_a_thread_keeps_the_exact_work_of_its_endpoint_function():
    """No factor is applied, not even 1.0: the instruction count stays the integer that the endpoint defines."""
    with contextlib.redirect_stdout(io.StringIO()):
        manager = SimulationScenarioManager.from_config(
            conf=_config({"arrival_interval_ns": 500 * MS, "parallel_user": 1, "duration": 1}))
        threads = manager.simulations_dict["x"].load_generator.execute_traffic()
    assert threads and all(type(t.original_instructions) is int and t.original_instructions == 200_000_000
                           for t in threads)


def test_requests_arrive_at_the_observed_times():
    result = _run({"arrival_times_ns": [0, 300 * MS, 1250 * MS], "parallel_user": 1})
    assert result["arrivals"] == [0, 300 * MS, 1250 * MS]
    assert result["latencies"] == [pytest.approx(100 * MS / FULL, rel=1e-6)] * 3


def test_a_request_does_the_observed_amount_of_work():
    # the second request did half the work of the endpoint function, the third twice as much
    result = _run({"arrival_times_ns": [0, 1000 * MS, 2000 * MS], "demand_factors": [1.0, 0.5, 2.0]})
    assert result["latencies"] == [pytest.approx(work * MS / FULL, rel=1e-6) for work in (100, 50, 200)]


def test_demand_factors_can_be_given_per_microservice():
    traffic = {"arrival_times_ns": [0, 1000 * MS]}
    by_name = _run({**traffic, "demand_factors": {"s1": [1.0, 3.0]}})
    assert by_name["latencies"] == [pytest.approx(work * MS / FULL, rel=1e-6) for work in (100, 300)]
    # factors for a microservice that is not in the chain change nothing
    other = _run({**traffic, "demand_factors": {"another-service": [9.0, 9.0]}})
    assert other["latencies"] == [pytest.approx(100 * MS / FULL, rel=1e-6)] * 2


def test_observed_work_counts_against_the_cpu_quota():
    """A limit of 300 millicores as a quota: 30 ms of CPU per 100 ms period (see tests/test_cfs_bandwidth)."""
    before = (Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns)
    Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns = True, 100 * MS, 0
    try:
        # 100 ms x 0.2 = 20 ms of CPU fits into the quota; 100 ms x 0.5 = 50 ms needs a second period
        result = _run({"arrival_times_ns": [0, 1000 * MS], "demand_factors": [0.2, 0.5]}, limit_millicores=300)
    finally:
        Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns = before
    assert result["latencies"] == [pytest.approx(20 * MS / FULL, rel=1e-6),
                                   pytest.approx((100 + 20 / FULL) * MS, rel=1e-6)]


def test_an_observed_traffic_is_checked_when_it_is_defined():
    assert TrafficPrototype(name="t", arrival_times_ns=[0, 5, 5]).requests_count == 3   # equal times: one batch
    with pytest.raises(ValueError):
        TrafficPrototype(name="t", arrival_times_ns=[])
    with pytest.raises(ValueError):
        TrafficPrototype(name="t", arrival_times_ns=[10, 5])
    with pytest.raises(ValueError):
        TrafficPrototype(name="t", arrival_times_ns=[0, 5], demand_factors=[1.0])
    with pytest.raises(ValueError):
        TrafficPrototype(name="t", arrival_times_ns=[0, 5], demand_factors=[1.0, 0.0])

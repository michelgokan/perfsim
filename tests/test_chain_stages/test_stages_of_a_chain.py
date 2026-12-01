"""Tests for chains of several microservices: when a stage starts, and which stages run.

Two rules, each of which was broken:

1. The next microservice of a request starts when the previous one is done. It used to start only when the next
   batch of requests arrived, if no other thread was active at that moment: the event loop moved the clock to that
   arrival. With two requests per second, a request through a(50 ms) -> b(10 ms) then took half a second.
2. Every microservice of a chain runs, in whatever order the edges of the chain are listed. The subchains used to be
   extracted from the first node that the edges mentioned, not from the root, so a chain whose edges were listed
   bottom-up ran only its first level.

No CPU limit binds unless a test says so; every microservice has a core of its own. As in the other tests, a thread
that has a core to itself does 1.024 seconds of work per second (PerfSim's convention), so "60 ms of CPU" takes
60 / 1.024 ms.
"""
import contextlib
import io

import pytest

from perfsim import SimulationScenarioManager
from perfsim.environment.settings import Settings

CLOCK_HZ = 2_000_000_000
MS = 1_000_000  # nanoseconds
FULL = 1.024    # work per second of a thread that has a core to itself (PerfSim's convention)


def _config(cpu_ms: dict, nodes: dict, edges: list, interval_ms: int, limit_millicores: int = 1000) -> dict:
    """A chain: ``cpu_ms`` maps a microservice to the CPU time of one call, ``nodes`` a node to its microservice."""
    def endpoint(ms):
        return {"instructions": [int(ms / 1000 * CLOCK_HZ)], "avg_cpi": [1.0], "avg_cpu_usage": [1],
                "memory_accesses": [0], "single_core_isolated_cache_misses": [0],
                "single_core_isolated_cache_refs": [1], "avg_cache_miss_penalty": [0], "avg_blkio_rw": [0],
                "request_timeout": -1}
    return {
        "prototypes": {
            "microservices": {name: {"work": endpoint(ms)} for name, ms in cpu_ms.items()},
            "hosts": {"node": {"cores_count": 8, "cpu_clock_rate": CLOCK_HZ, "ram_speed": 2675787694,
                               "memory_capacity": 16, "storage_speed": 10695000, "storage_capacity": 100,
                               "network_bandwidth": 117300000}},
            "routers": {"r": {"latency": 0, "bandwidth": 1250000000, "ports_count": 8}},
            "links": {"l": {"latency": 0}},
            "traffics": {"t": {"arrival_interval_ns": interval_ms * MS, "parallel_user": 1, "duration": 1}}},
        "equipments": {"hosts": {"h1": "node"}, "routers": {"rho1": "r"}},
        "topologies": {"tau": {"nodes": {"rho1": {"type": "router", "name": "rho1"},
                                         "h1": {"type": "host", "name": "h1"}},
                               "edges": {"l1": {"link_type": "l", "connection": ["rho1", "h1"]},
                                         "l2": {"link_type": "l", "connection": ["h1", "rho1"]}},
                               "egress_err": 0.0, "ingress_err": 0.0}},
        "service_chains": {"chain": {"nodes": {node: {"microservice": name, "endpoint": "work"}
                                               for node, name in nodes.items()},
                                     "edges": {f"e{i}": {"request_size": 0, "connection": list(edge)}
                                               for i, edge in enumerate(edges, start=1)}}},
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
                                           name: {"replica_count": 1, "resource_allocation_scenario": "ras"}
                                           for name in cpu_ms}}],
                                       "affinity_scenarios": [], "placement_algorithm": "1", "topology": "tau",
                                       "network_timeout": -1,
                                       "debug": {"debug_level": 0, "log_cpu_events": False,
                                                 "log_timeline": False}}}}


def _latencies_ns(*args, **kwargs) -> list:
    """Latencies of the requests of one simulated second, in the order of their arrival."""
    with contextlib.redirect_stdout(io.StringIO()):
        manager = SimulationScenarioManager.from_config(conf=_config(*args, **kwargs))
        manager.simulations_dict["x"].load_generator.execute_traffic()
        result = manager.get_all_latencies()["simulation_scenarios"]["x"]["service_chains"]["chain"]
    return [latency for per_request in result["latencies"]["iterations"].values() for latency in per_request.values()]


LINE = ({"a": 50, "b": 10}, {"n1": "a", "n2": "b"}, [("n1", "n2")])


def test_the_next_microservice_starts_when_the_previous_one_is_done():
    # two requests per second: a is done long before the second request arrives, and b must not wait for it
    assert _latencies_ns(*LINE, interval_ms=500) == [pytest.approx(60 * MS / FULL, rel=1e-6)] * 2


def test_the_branches_of_a_fork_run_at_the_same_time():
    # a(10) calls b(20) and c(40): the request is done when the longer branch is
    fork = ({"a": 10, "b": 20, "c": 40}, {"n1": "a", "n2": "b", "n3": "c"}, [("n1", "n2"), ("n1", "n3")])
    assert _latencies_ns(*fork, interval_ms=500) == [pytest.approx(50 * MS / FULL, rel=1e-6)] * 2


def test_every_microservice_runs_in_whatever_order_the_edges_are_listed():
    # a(10) -> b(20) -> d(80) -> e(160) and a -> c(40) -> f(80) -> g(160): 10 + 40 + 80 + 160 = 290 ms
    cpu_ms = {"a": 10, "b": 20, "c": 40, "d": 80, "e": 160, "f": 80, "g": 160}
    nodes = {"n1": "a", "n2": "b", "n3": "d", "n4": "e", "n5": "c", "n6": "f", "n7": "g"}
    top_down = [("n1", "n2"), ("n2", "n3"), ("n3", "n4"), ("n1", "n5"), ("n5", "n6"), ("n6", "n7")]
    bottom_up = [("n3", "n4"), ("n2", "n3"), ("n1", "n2"), ("n6", "n7"), ("n5", "n6"), ("n1", "n5")]
    for edges in (top_down, bottom_up, top_down[::-1]):
        assert _latencies_ns(cpu_ms, nodes, edges, interval_ms=1000) == [pytest.approx(290 * MS / FULL, rel=1e-6)]


def test_the_next_microservice_starts_on_time_under_a_cpu_quota_too():
    """300 millicores as a quota (see tests/test_cfs_bandwidth): a(50) runs 30 ms, waits for the period that starts
    at 100 ms and runs its last 20 ms; then b(10) runs, within its own quota."""
    before = (Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns)
    Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns = True, 100 * MS, 0
    try:
        latencies = _latencies_ns(*LINE, interval_ms=500, limit_millicores=300)
    finally:
        Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_period_ns, Settings.cfs_bandwidth_phase_ns = before
    assert latencies == [pytest.approx((100 + 20 / FULL + 10 / FULL) * MS, rel=1e-6)] * 2

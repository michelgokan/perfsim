"""Tests for the settings of the cache contention model: its coefficients and which threads count as co-located.

The model (PerfSim paper, Eq. 10 to 15): a thread whose endpoint function declares memory accesses, cache misses
and a miss penalty runs slower than its instructions and CPI alone say, and slower still next to other active
threads. With the settings of these tests a thread alone runs at full speed and one with ``n`` co-located active
threads takes ``1 + A * ln(n)`` times as long, so the expected durations can be written down.

Two services with one thread per request on one host. As in the other tests, a thread that has a core to itself
does 1.024 seconds of work per second (PerfSim's convention), so "100 ms of CPU" takes 100 / 1.024 ms.
"""
import contextlib
import io
import math

import pytest

from perfsim import SimulationScenarioManager
from perfsim.environment.settings import Settings

CLOCK_HZ = 2_000_000_000
MS = 1_000_000  # nanoseconds
FULL = 1.024    # work per second of a thread that has a core to itself (PerfSim's convention)
A = 0.5         # the contention coefficient of these tests


def _config(cores: int, intensity: float) -> dict:
    """Two services, 100 ms of CPU per request each; ``intensity`` is memory accesses per instruction (the miss
    rate in isolation and the miss penalty are 1, so it is also the cycles per instruction that a cache factor of
    1 adds)."""
    instructions = int(100 / 1000 * CLOCK_HZ)
    endpoint = {"instructions": [instructions], "avg_cpi": [1.0], "avg_cpu_usage": [1],
                "memory_accesses": [int(intensity * instructions)], "single_core_isolated_cache_misses": [1],
                "single_core_isolated_cache_refs": [1], "avg_cache_miss_penalty": [1], "avg_blkio_rw": [0],
                "request_timeout": -1}
    one_request = {"arrival_times_ns": [0], "parallel_user": 1}
    return {
        "prototypes": {
            "microservices": {"s1": {"work": endpoint}, "s2": {"work": endpoint}},
            "hosts": {"node": {"cores_count": cores, "cpu_clock_rate": CLOCK_HZ, "ram_speed": 2675787694,
                               "memory_capacity": 16, "storage_speed": 10695000, "storage_capacity": 100,
                               "network_bandwidth": 117300000}},
            "routers": {"r": {"latency": 0, "bandwidth": 1250000000, "ports_count": 8}},
            "links": {"l": {"latency": 0}},
            "traffics": {"t": one_request}},
        "equipments": {"hosts": {"h1": "node"}, "routers": {"rho1": "r"}},
        "topologies": {"tau": {"nodes": {"rho1": {"type": "router", "name": "rho1"},
                                         "h1": {"type": "host", "name": "h1"}},
                               "edges": {"l1": {"link_type": "l", "connection": ["rho1", "h1"]},
                                         "l2": {"link_type": "l", "connection": ["h1", "rho1"]}},
                               "egress_err": 0.0, "ingress_err": 0.0}},
        "service_chains": {"c1": {"nodes": {"n1": {"microservice": "s1", "endpoint": "work"}}, "edges": {}},
                           "c2": {"nodes": {"n1": {"microservice": "s2", "endpoint": "work"}}, "edges": {}}},
        "resource_allocation_scenarios": {"ras": {"cpu_requests": -1, "cpu_limits": -1,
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
                                                            "service_chains": {"c1": {"traffic_type": "t"},
                                                                               "c2": {"traffic_type": "t"}}},
                                       "scaling_scenarios": [{"microservice": {
                                           "s1": {"replica_count": 1, "resource_allocation_scenario": "ras"},
                                           "s2": {"replica_count": 1, "resource_allocation_scenario": "ras"}}}],
                                       "affinity_scenarios": [], "placement_algorithm": "1", "topology": "tau",
                                       "network_timeout": -1,
                                       "debug": {"debug_level": 0, "log_cpu_events": False,
                                                 "log_timeline": False}}}}


def _latencies(cores: int, intensity: float = 1.0) -> list:
    """Latency (ns) of the one request of each of the two services, which arrive together."""
    with contextlib.redirect_stdout(io.StringIO()):
        manager = SimulationScenarioManager.from_config(conf=_config(cores, intensity))
        manager.simulations_dict["x"].load_generator.execute_traffic()
        chains = manager.get_all_latencies()["simulation_scenarios"]["x"]["service_chains"]
    flat = lambda table: [v for per_arrival in table["iterations"].values() for v in per_arrival.values()]
    return [flat(chains[name]["latencies"])[0] for name in ("c1", "c2")]


@pytest.fixture
def contention():
    """Coefficients under which a thread alone is not slowed down and n co-located threads cost 1 + A ln(n)."""
    before = (Settings.cache_contention_coefficients, Settings.cache_cpu_size_coefficients,
              Settings.cache_contention_scope)
    Settings.cache_contention_coefficients = (A, -1.0)   # cache factor A ln(n): nothing for a thread alone
    Settings.cache_cpu_size_coefficients = (0.0, 0.0)     # the size of the allocation plays no part here
    yield Settings
    (Settings.cache_contention_coefficients, Settings.cache_cpu_size_coefficients,
     Settings.cache_contention_scope) = before


def test_defaults_are_the_published_regressions():
    assert Settings.cache_contention_coefficients == (0.033420389, 0.003341528)
    assert Settings.cache_cpu_size_coefficients == (-0.02509033, 0.17859156)
    assert Settings.cache_contention_scope == "core"


def test_two_threads_on_two_cores_do_not_disturb_each_other_by_default(contention):
    # each thread has a core of the pair to itself: with the scope "core" each counts only itself
    assert _latencies(cores=2) == [pytest.approx(100 * MS / FULL, rel=1e-6)] * 2


def test_with_the_scope_pair_the_sibling_slows_a_thread_down(contention):
    contention.cache_contention_scope = "pair"
    # two active threads in the pair for the whole run: each takes 1 + A ln(2) times as long
    assert _latencies(cores=2) == [pytest.approx(100 * MS / FULL * (1 + A * math.log(2)), rel=1e-6)] * 2


def test_the_slowdown_scales_with_the_memory_intensity_of_the_thread(contention):
    contention.cache_contention_scope = "pair"
    assert _latencies(cores=2, intensity=0.2) == [pytest.approx(100 * MS / FULL * (1 + 0.2 * A * math.log(2)), rel=1e-6)] * 2


def test_a_thread_without_memory_accesses_is_never_slowed_down(contention):
    contention.cache_contention_scope = "pair"
    assert _latencies(cores=2, intensity=0.0) == [pytest.approx(100 * MS / FULL, rel=1e-6)] * 2


def test_two_pairs_do_not_disturb_each_other(contention):
    contention.cache_contention_scope = "pair"
    # four cores are two pairs; the load balancer puts the two threads on different pairs
    assert _latencies(cores=4) == [pytest.approx(100 * MS / FULL, rel=1e-6)] * 2


def test_an_unknown_scope_is_refused(contention):
    contention.cache_contention_scope = "socket"
    with pytest.raises(ValueError, match="cache_contention_scope"):
        _latencies(cores=2)

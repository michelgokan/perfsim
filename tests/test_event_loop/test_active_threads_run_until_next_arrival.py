"""Regression test for the event loop of the load generator.

Scenario without any contention: one best-effort service with one thread per request on a host that has more cores
than there are requests. Requests arrive every 0.3 s and each needs about 1 s of CPU, so several of them overlap,
and each of them has a core of its own. Every request must therefore take exactly as long as a request that runs
alone.

Before the fix, the loop went from "RUN THREADS" straight to "REQUEST" when a thread finished before the next batch
of requests arrived. "REQUEST" moves the clock to that arrival, and the threads that were still running did no work
in between. In this scenario the second, third and fourth request then took 1.2 s instead of about 0.98 s.
"""
import contextlib
import io

from perfsim import SimulationScenarioManager

CLOCK_HZ = 2_000_000_000
CPU_SECONDS_PER_REQUEST = 1.0


def _config(arrival_interval_ns: int, duration_s: int, cores: int) -> dict:
    endpoint = {"instructions": [int(CPU_SECONDS_PER_REQUEST * CLOCK_HZ)], "avg_cpi": [1.0], "avg_cpu_usage": [1],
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
            "traffics": {"t": {"arrival_interval_ns": arrival_interval_ns, "parallel_user": 1,
                               "duration": duration_s}}},
        "equipments": {"hosts": {"h1": "node"}, "routers": {"rho1": "r"}},
        "topologies": {"tau": {"nodes": {"rho1": {"type": "router", "name": "rho1"},
                                         "h1": {"type": "host", "name": "h1"}},
                               "edges": {"l1": {"link_type": "l", "connection": ["rho1", "h1"]},
                                         "l2": {"link_type": "l", "connection": ["h1", "rho1"]}},
                               "egress_err": 0.0, "ingress_err": 0.0}},
        "service_chains": {"chain": {"nodes": {"n1": {"microservice": "s1", "endpoint": "work"}}, "edges": {}}},
        # best effort: no CPU request and no CPU limit
        "resource_allocation_scenarios": {"ras": {"cpu_requests": -1, "cpu_limits": -1, "memory_capacity": 0,
                                                  "ingress_bw": "", "egress_bw": "", "ingress_latency": 0,
                                                  "egress_latency": 0, "blkio_capacity": 0}},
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


def _latencies_ns(arrival_interval_ns: int, duration_s: int, cores: int = 8) -> list:
    with contextlib.redirect_stdout(io.StringIO()):
        manager = SimulationScenarioManager.from_config(conf=_config(arrival_interval_ns, duration_s, cores))
        manager.simulations_dict["x"].load_generator.execute_traffic()
        result = manager.get_all_latencies()["simulation_scenarios"]["x"]["service_chains"]["chain"]
    return [latency for per_request in result["latencies"]["iterations"].values() for latency in per_request.values()]


def test_overlapping_requests_without_contention_take_as_long_as_one_alone():
    alone = _latencies_ns(arrival_interval_ns=1_000_000_000, duration_s=1)
    assert len(alone) == 1

    overlapping = _latencies_ns(arrival_interval_ns=300_000_000, duration_s=2)
    assert len(overlapping) == 6            # arrivals at 0, 0.3, ..., 1.5 s; the first ends before the fifth arrives

    assert overlapping == [alone[0]] * len(overlapping)

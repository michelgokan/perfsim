#!/usr/bin/env python3
"""Compare PerfSim with measured response times under CPU limits.

``workloads.json`` holds 28 measured workloads: four workloads of sfc-stress (https://github.com/michelgokan/sfc-stress)
on seven machine types of Google Compute Engine, each under ten CPU limits around the CPU that the workload uses
without a limit. For every limit it gives the mean response time over 40 load tests on a real machine.

This script simulates every workload under every limit twice:

  default  ``Settings.cfs_bandwidth_control = False``: a limit slows the threads of the replica down all the time;
  quota    ``Settings.cfs_bandwidth_control = True``: a limit is a quota of CPU time per 100 ms period, as the Linux
           kernel enforces it. The kernel's periods are not aligned with the arrival of requests, so the prediction
           is the mean over five phases of the period (10, 30, 50, 70 and 90 ms).

and prints the mean absolute percentage error of each against the measurements.

A workload is modelled from one measured number per service: the CPU seconds that one call needs
(``demand_s``, from the kernel's accounting in load tests without a limit), split evenly over the threads of the call,
as instructions at CPI 1. The simulated node has the clock rate and memory of the measured machine. Single services
have one core, as on the real machine. The chain of five services has four cores in the simulation and three on
the real machine, because PerfSim does not finish with three cores and CPU limits (see ``README.md``).

usage: python validation/cpu_limits/validate.py [--only A_cpu15x1_r8] [--out predictions.json] [--skip-quota]

``--skip-quota`` runs only the default mode. It is for a version of PerfSim that does not have the setting, for
example to measure the error of an older commit with the same workloads.
"""
import argparse
import contextlib
import io
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from perfsim import SimulationScenarioManager  # noqa: E402
from perfsim.environment.settings import Settings  # noqa: E402

PHASES_NS = (10e6, 30e6, 50e6, 70e6, 90e6)


def endpoint(service: dict, clock: int) -> dict:
    threads = int(service["threads"])
    per_thread = int(service["demand_s"] / threads * clock)
    return {"instructions": [per_thread] * threads, "avg_cpi": [1.0] * threads, "avg_cpu_usage": [1] * threads,
            "memory_accesses": [0] * threads, "single_core_isolated_cache_misses": [0] * threads,
            "single_core_isolated_cache_refs": [1] * threads, "avg_cache_miss_penalty": [0] * threads,
            "avg_blkio_rw": [0] * threads, "request_timeout": -1}


def config(workload: dict, limit_m: int) -> dict:
    clock, services = int(workload["clock_hz"]), workload["services"]
    return {
        "prototypes": {
            "microservices": {name: {"work": endpoint(service, clock)} for name, service in services.items()},
            # cores, clock rate and memory mirror the measured machine; the other values are PerfSim's example defaults
            "hosts": {"node": {"cores_count": int(workload["cores"]), "cpu_clock_rate": clock, "ram_speed": 2675787694,
                               "memory_capacity": int(round(workload["memory_gb"])), "storage_speed": 10695000,
                               "storage_capacity": 100, "network_bandwidth": 117300000}},
            "routers": {"r": {"latency": 0, "bandwidth": 1250000000, "ports_count": 8}},
            "links": {"l": {"latency": 0}},
            "traffics": {"t": {"arrival_interval_ns": int(1e9 / workload["rate_per_s"]), "parallel_user": 1,
                               "duration": int(workload["duration_s"])}}},
        "equipments": {"hosts": {"h1": "node"}, "routers": {"rho1": "r"}},
        "topologies": {"tau": {"nodes": {"rho1": {"type": "router", "name": "rho1"},
                                         "h1": {"type": "host", "name": "h1"}},
                               "edges": {"l1": {"link_type": "l", "connection": ["rho1", "h1"]},
                                         "l2": {"link_type": "l", "connection": ["h1", "rho1"]}},
                               "egress_err": 0.0, "ingress_err": 0.0}},
        "service_chains": {"chain": {"nodes": {node: {"microservice": service, "endpoint": "work"}
                                               for node, service in workload["nodes"].items()},
                                     "edges": {f"e{i}": {"request_size": 0, "connection": list(edge)}
                                               for i, edge in enumerate(workload["edges"], start=1)}}},
        # every service gets the same limit, and a CPU request equal to it, as in the measurements
        "resource_allocation_scenarios": {"ras": {"cpu_requests": int(limit_m), "cpu_limits": int(limit_m),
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
                                           for name in services}}],
                                       "affinity_scenarios": [], "placement_algorithm": "1", "topology": "tau",
                                       "network_timeout": -1,
                                       "debug": {"debug_level": 0, "log_cpu_events": False,
                                                 "log_timeline": False}}}}


def mean_response_s(workload: dict, limit_m: int) -> float:
    # A limit above what the node has cannot bind, and PerfSim cannot place such a pod: use the node's size.
    limit_m = min(int(limit_m), int(workload["cores"]) * 1000 // len(workload["services"]))
    with contextlib.redirect_stdout(io.StringIO()):
        manager = SimulationScenarioManager.from_config(conf=config(workload, limit_m))
        manager.simulations_dict["x"].load_generator.execute_traffic()
        result = manager.get_all_latencies()["simulation_scenarios"]["x"]["service_chains"]["chain"]
    return float(result["avg_latency"]) / 1e9


def predict(workload: dict, limit_m: int, quota: bool) -> float:
    if not hasattr(Settings, "cfs_bandwidth_control"):     # a version of PerfSim from before the setting existed
        if quota:
            raise SystemExit("this version of PerfSim has no Settings.cfs_bandwidth_control; use --skip-quota")
        return mean_response_s(workload, limit_m)
    before = (Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_phase_ns)
    try:
        Settings.cfs_bandwidth_control = quota
        if not quota:
            return mean_response_s(workload, limit_m)
        values = []
        for phase in PHASES_NS:
            Settings.cfs_bandwidth_phase_ns = phase
            values.append(mean_response_s(workload, limit_m))
        return sum(values) / len(values)
    finally:
        Settings.cfs_bandwidth_control, Settings.cfs_bandwidth_phase_ns = before


def error(rows: list, key: str, at_or_above_need: bool = False) -> float:
    rows = [r for r in rows if not at_or_above_need or r["limit_m"] >= r["need_m"]]
    return 100 * sum(abs(r[key] - r["measured"]) / r["measured"] for r in rows) / len(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default=None, help="only workloads whose name contains this text")
    parser.add_argument("--out", default=str(HERE / "predictions.json"))
    parser.add_argument("--skip-quota", action="store_true", help="run only the default mode")
    args = parser.parse_args()
    modes = ("default",) if args.skip_quota else ("default", "quota")
    workloads = [w for w in json.load(open(HERE / "workloads.json")) if args.only is None or args.only in w["name"]]
    rows = []
    for workload in workloads:
        for limit in workload["limits_m"]:
            rows.append(dict(name=workload["name"], workload=workload["workload"], limit_m=limit,
                             need_m=workload["cpu_used_without_limit_m"],
                             measured=workload["measured_mean_response_s"][str(limit)],
                             **{mode: round(predict(workload, limit, quota=(mode == "quota")), 6) for mode in modes}))
        print(f"{workload['name']}: done", flush=True)
    json.dump(dict(phases_ns=list(PHASES_NS), rows=rows), open(args.out, "w"), indent=1)

    print(f"\nmean absolute percentage error against the measured mean response time ({len(rows)} settings)")
    head = "".join(f"{mode:>10}" for mode in modes)
    print(f"{'workload':<16}{'settings':>9}{head}   {'limit >= CPU used without a limit:':<36}{head}")
    groups = sorted({r["workload"] for r in rows})
    for name, part in [(g, [r for r in rows if r["workload"] == g]) for g in groups] + [("all", rows)]:
        print(f"{name:<16}{len(part):>9}" + "".join(f"{error(part, mode):>9.1f}%" for mode in modes) + f"   {'':<36}"
              + "".join(f"{error(part, mode, True):>9.1f}%" for mode in modes))


if __name__ == "__main__":
    main()

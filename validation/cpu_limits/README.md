# CPU limits: PerfSim against measurements

This folder checks one thing: how well PerfSim predicts the mean response time of a service that runs under a
CPU limit. It holds the measurements, the script that simulates the same situations, and the predictions that
the script gave.

```
python validation/cpu_limits/validate.py                      # all 28 workloads, about 4 minutes
python validation/cpu_limits/validate.py --only A_cpu15x1_r8  # one workload on the seven machine types
python validation/cpu_limits/validate.py --skip-quota         # only the default mode (also works on older commits)
```

## Result

Mean absolute percentage error of the predicted mean response time, over 280 settings
(28 workloads x 10 CPU limits):

| workload | settings | commit `f1f1caf` | default mode | quota mode |
|---|---:|---:|---:|---:|
| `A_cpu15x1_r8` one service, one thread, 8 requests/s | 70 | 173.3% | 79.8% | 19.6% |
| `C_cpu30x2_r2` one service, two threads, 2 requests/s | 70 | 52.2% | 7.8% | 3.3% |
| `M_mem48x1_r8` one service, memory work, 8 requests/s | 70 | 119.6% | 55.9% | 16.1% |
| `X_chain5_r4` five services, 4 requests/s | 70 | 1243.7% | 57.9% | 32.8% |
| all | 280 | 397.2% | 50.4% | 18.0% |

Only the 212 settings whose limit is at least the CPU that the workload uses without a limit:

| | commit `f1f1caf` | default mode | quota mode |
|---|---:|---:|---:|
| mean absolute percentage error | 432.2% | 59.4% | 16.1% |
| median of predicted / measured | 1.82 | 1.44 | 1.01 |

The three columns:

- **commit `f1f1caf`** is `main` before the two changes described here. Most of its error comes from a bug:
  when all running threads needed longer than the time to the next arrival of requests, the clock jumped to
  that arrival without running them (fixed in `perfsim/traffic/load_generator.py`, test in
  `tests/test_event_loop`). The column was produced with `--skip-quota` on that commit.
- **default mode** is the code with that fix and `Settings.cfs_bandwidth_control = False`. A limit of L millicores
  makes the threads of the replica run at L/1000 of a core all the time.
- **quota mode** is `Settings.cfs_bandwidth_control = True`. A limit of L millicores gives the replica
  L/1000 x 100 ms of CPU time in every period of 100 ms. It runs at full speed until that time is used up and
  then waits for the next period. This is how the Linux kernel enforces a limit
  ([CFS bandwidth control](https://docs.kernel.org/scheduler/sched-bwc.html)). Tests in `tests/test_cfs_bandwidth`.

`predictions.json` has one row per setting with the measured value and both predictions, so the tables can be
recomputed without running the simulator.

**The chain rows changed with the fix of chains** (`tests/test_chain_stages`). `workloads.json` lists the edges of
the chain callee first, and before that fix PerfSim then simulated only the first level of the chain. The earlier
version of this table had 46.9% (default mode) and 33.6% (quota mode) for the chain, from that incomplete
simulation. With all five services simulated the default mode is further off and the quota mode is about where it
was, so the earlier agreement of the quota mode was partly for the wrong reason. The column of commit `f1f1caf`
was not computed again; on that commit the chain is simulated incompletely as well. The rows of the three
workloads with one service are unchanged.

## The measurements

`workloads.json` has 28 entries: four workloads on seven machine types of Google Compute Engine
(`e2-standard-4`, `n2-standard-4`, `n2-highmem-4`, `c2-standard-4`, `c3-standard-4`, `n2d-highcpu-4`,
`t2d-standard-4`, zone `us-central1-a`, Debian 12, kernel 6.1, control groups v2).

- The services are unmodified [sfc-stress](https://github.com/michelgokan/sfc-stress) (commit `ecf92f6`,
  Node.js 16.15.1). Each service is one process in its own control group, and the limit is written to `cpu.max`
  with a period of 100 ms. This is the mechanism behind a Kubernetes CPU limit; no Kubernetes was involved.
- A load generator on its own core sends requests at a fixed rate (open loop) and records every response time.
  One load test lasts 6 to 12 seconds.
- A workload with one service runs on one core. The five services of the chain share three cores; `s1` calls
  `s2` and `s3` at the same time, both call `s4`, `s4` calls `s5`, and every call waits for its answer. All five
  services get the same limit.
- On every machine the CPU that the workload uses without a limit was measured first
  (`cpu_used_without_limit_m`). The ten limits are 0.85 to 2 times that value.
- Every limit was measured in 40 load tests, in random order with the other limits.
  `measured_mean_response_s` is the mean over the 40 load tests of the mean response time of a load test.

The raw records of the load tests are not in this repository.

## How a workload is simulated

One measured number per service goes into the model: the CPU seconds that one call needs (`demand_s`, from the
kernel's accounting in load tests without a limit). It is split evenly over the threads of the call and given to
PerfSim as instructions at one cycle per instruction. The simulated host has the clock rate and the memory of the
measured machine. Nothing is fitted to the response times.

In quota mode the result depends on where the periods of 100 ms lie relative to the arrivals. On a real machine
this is arbitrary, so the script simulates five positions (`Settings.cfs_bandwidth_phase_ns` = 10, 30, 50, 70
and 90 ms) and takes the mean.

## What is still off

- **Limits below what the workload needs** (68 settings). The service is overloaded and the response time grows
  during the whole load test. Both modes are about equally far off there (22.2% and 23.7%).
- **The chain.** For limits that are high enough, quota mode predicts 0.85 times the measured value at the
  median: about half of it just above what the workload needs, and more than it from 1.3 times that on. The
  error stays at 32.8% overall. The cause is not established. Two differences are known: the simulated
  host has four cores and the real services had three (next point), and a call between two services costs nothing in the simulated scenario
  (latency 0, request size 0).
- **Three cores with CPU limits.** The simulation of the chain does not finish on a host with three cores when
  the services have CPU limits. This is why the chain is simulated with four cores. It is a separate problem and
  is not fixed here.
- **A thread that is alone on a core runs at 1.024 times the clock rate**, because a core has 1024 shares and a
  full core is counted as 1000 millicores. Service times of such a thread are 2.3% short for this reason.

#  Copyright (C) 2020 Michel Gokan Khan
#  This program is free software; you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation; either version 2 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License along
#  with this program; if not, write to the Free Software Foundation, Inc.,
#  51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
#  This file is a part of the PerfSim project, which is now open source and available under the GPLv2.
#  Written by Michel Gokan Khan, February 2020

from __future__ import annotations

from copy import deepcopy
from math import floor
from typing import Union, List, Dict


class TrafficPrototype:
    """
    TrafficPrototype is a class that holds the traffic configuration, that later on can be used to
    generate traffic for various service chains using a load generator.

    A traffic is synthetic unless it says otherwise: an arrival interval and a duration, requests at a constant
    rate, and every request does the work that the endpoint functions of the service chain define. This is the
    traffic PerfSim always had, and nothing below changes how it is defined or simulated.

    Optionally, a traffic can replay a workload that was measured on a real system. Both inputs are optional and
    independent of each other; a scenario that gives neither is not affected by them in any way:

    * ``arrival_times_ns`` lists when each batch of requests arrived. If it is given, the arrival interval and the
      duration are not used.
    * ``demand_factors`` says how much work the requests of each arrival did, relative to the work that the
      endpoint functions define (1.0 = exactly that work, 1.2 = 20% more).
    """

    #: The total number of iterations that requests is going to be generated, which is calculated as the product of
    #: simulation duration times arrival rate. E.g., if simulation duration is 60 second, arrival rate is 10 requests
    #: per second, and number of parallel users are 30 then total number of iterations will be 10 * 60 = 600, in which
    #: 30 * 600 = 1800 requests will be generated in total.
    __iterations_count: int

    #: The delta time between two consecutive batch of requests (in nanoseconds)
    __arrival_interval_ns: int

    #: The number of parallel users.
    __parallel_users: int

    #: The duration in which the traffic is going to be simulated (in seconds).
    __duration: int

    #: The total number of requests that will be generated.
    __requests_count: int

    #: The time in second at which the first request is going to be generated.
    __start_at: int

    #: The time in nanoseconds at which the last request is going to be generated.
    __arrival_table: list[int]

    #: Observed arrival times of the batches of requests (in nanoseconds), or None for a constant arrival rate.
    __observed_arrival_times_ns: Union[List[int], None]

    #: Observed work per batch of requests, relative to the work defined by the endpoint functions: one list for all
    #: microservices, or one list per microservice name. None means that every request does exactly the defined work.
    __demand_factors: Union[List[float], Dict[str, List[float]], None]

    def __init__(self, name: str, arrival_interval_ns: int = 1, duration: int = 1, parallel_user: int = 1,
                 start_at: int = 0, arrival_times_ns: List[int] = None,
                 demand_factors: Union[List[float], Dict[str, List[float]]] = None):
        self.name = name
        self.__arrival_interval_ns = arrival_interval_ns
        self.__duration = duration
        self.__parallel_user = parallel_user
        self.__start_at = start_at
        self.__arrival_table = []
        self.__observed_arrival_times_ns = self.__checked_arrival_times(arrival_times_ns)
        self.__demand_factors = demand_factors
        self.recalc_all_properties()
        self.__check_demand_factors()

    @staticmethod
    def __checked_arrival_times(arrival_times_ns: Union[List[int], None]) -> Union[List[int], None]:
        if arrival_times_ns is None:
            return None
        times = [int(round(t)) for t in arrival_times_ns]
        if len(times) == 0:
            raise ValueError("arrival_times_ns is empty: an observed traffic needs at least one arrival.")
        if times[0] < 0 or any(later < earlier for earlier, later in zip(times, times[1:])):
            raise ValueError("arrival_times_ns must be non-negative and in ascending order.")
        return times

    def __check_demand_factors(self):
        factors = self.__demand_factors
        if factors is None:
            return
        for values in (factors.values() if isinstance(factors, dict) else [factors]):
            if len(values) != self.__iterations_count:
                raise ValueError("demand_factors needs one value per arrival (" + str(self.__iterations_count) +
                                 "), got " + str(len(values)) + ".")
            if any(v <= 0 for v in values):
                raise ValueError("demand_factors must be positive: a request without work never finishes a thread.")

    @property
    def is_observed(self) -> bool:
        """True if the arrivals of this traffic were given explicitly (``arrival_times_ns``)."""
        return self.__observed_arrival_times_ns is not None

    @property
    def has_demand_factors(self) -> bool:
        """True if the work per request was given explicitly (``demand_factors``). False for every other traffic."""
        return self.__demand_factors is not None

    def demand_factor(self, iteration_id: int, microservice_name: str = None) -> float:
        """
        The work of the requests of one arrival, relative to the work that the endpoint function defines.

        :param iteration_id: The index of the arrival (the ``iteration_id`` of a request).
        :param microservice_name: The microservice that is about to serve the request.
        :return: 1.0 if no ``demand_factors`` were given, or none for this microservice.
        """
        factors = self.__demand_factors
        if isinstance(factors, dict):
            factors = factors.get(microservice_name)
        if factors is None:
            return 1.0
        return factors[iteration_id]

    @property
    def arrival_table(self):
        return self.__arrival_table

    @arrival_table.setter
    def arrival_table(self, v):
        raise NotImplementedError("You can't directly set arrival table! Change other parameters instead or "
                                  "call recalc_arrival_table method.")

    @property
    def start_at(self):
        return self.__start_at

    @start_at.setter
    def start_at(self, v):
        self.__start_at = v
        self.recalc_all_properties()

    @property
    def arrival_interval_ns(self):
        return self.__arrival_interval_ns

    @arrival_interval_ns.setter
    def arrival_interval_ns(self, v):
        self.__arrival_interval_ns = v
        self.recalc_all_properties()

    @property
    def duration(self):
        return self.__duration

    @duration.setter
    def duration(self, v):
        self.__duration = v
        self.recalc_all_properties()

    @property
    def parallel_user(self):
        return self.__parallel_user

    @parallel_user.setter
    def parallel_user(self, v):
        self.__parallel_user = v
        self.recalc_all_properties()

    @property
    def iterations_count(self):
        """
        Total number of batch request arrivals
        """
        return self.__iterations_count

    @iterations_count.setter
    def iterations_count(self, v):
        raise Exception(
            "You can't directly set iterations count in the simulation! Change arrival_interval_ns and/or duration instead.")

    @property
    def requests_count(self):
        return self.__requests_count

    @requests_count.setter
    def requests_count(self, v):
        raise Exception("You can't directly set total requests count in the simulation! "
                        "Change arrival_interval_ns, duration and/or parallel_user instead.")

    def recalc_iterations_count(self) -> int:
        if self.__observed_arrival_times_ns is not None:
            self.__iterations_count = len(self.__observed_arrival_times_ns)
        else:
            self.__iterations_count = floor(self.__duration * 1000000000 / self.__arrival_interval_ns)
        return self.__iterations_count

    def recalc_requests_count(self) -> int:
        self.__requests_count = self.__iterations_count * self.__parallel_user
        return self.__requests_count

    def recalc_arrival_table(self):
        if self.__observed_arrival_times_ns is not None:
            self.__arrival_table = list(self.__observed_arrival_times_ns)
        elif self.__start_at > self.__duration:
            self.__arrival_table = []
        else:
            self.__arrival_table = [self.__start_at * 10 ** 9]
            for i in range(1, self.__iterations_count):
                self.arrival_table.append(self.arrival_table[i - 1] + self.__arrival_interval_ns)

    def recalc_all_properties(self):
        self.recalc_iterations_count()
        self.recalc_requests_count()
        self.recalc_arrival_table()

    @staticmethod
    def copy_to_dict(traffic_prototypes: Union[List[TrafficPrototype], Dict[str, TrafficPrototype]]) \
            -> Dict[str, TrafficPrototype]:
        if isinstance(traffic_prototypes, dict):
            return deepcopy(traffic_prototypes)
        else:
            traffic_prototypes_dict = {}

            for _traffic_prototype in traffic_prototypes:
                traffic_prototypes_dict[_traffic_prototype.name] = deepcopy(_traffic_prototype)

            return traffic_prototypes_dict

    @staticmethod
    def from_config(conf: Dict = None) -> dict[str, TrafficPrototype]:
        traffic_prototypes_dict = {}

        for _traffic_id, _traffic_name in enumerate(conf):
            _traffic = conf[_traffic_name]
            if "arrival_times_ns" in _traffic:
                # An observed traffic: its arrivals are given, so it needs neither an interval nor a duration.
                traffic_prototypes_dict[_traffic_name] = \
                    TrafficPrototype(name=_traffic_name,
                                     parallel_user=_traffic.get("parallel_user", 1),
                                     arrival_times_ns=_traffic["arrival_times_ns"],
                                     demand_factors=_traffic.get("demand_factors"))
            else:
                # A synthetic traffic, defined exactly as before: all three keys are required.
                traffic_prototypes_dict[_traffic_name] = \
                    TrafficPrototype(name=_traffic_name,
                                     arrival_interval_ns=_traffic["arrival_interval_ns"],
                                     duration=_traffic["duration"],
                                     parallel_user=_traffic["parallel_user"],
                                     demand_factors=_traffic.get("demand_factors"))

        return traffic_prototypes_dict

# Bifrost Agent

Makes this machine one more node of your [Bifrost](https://github.com/zurdi15/bifrost) hub:
CPU, memory, temperature, network, disks and the containers Home Assistant runs.

## Setup

1. In **Configuration**, set the hub URL and its enroll token, and save.
2. In **Info**, turn **Protection mode** off. Home Assistant keeps every app away from the
   host, and the host is what this one reports. With it on, the agent stops and says so in the log.
3. Start the app. The node shows up in the hub, waiting for approval if the hub does not
   approve new nodes by itself.

## What it can do

With protection off the app has full access to the machine, like any Bifrost agent that
sees Docker. It only reads unless **Container control** is on, which also lets the hub
restart containers and read their logs. It cannot reboot the machine.

SMART appears when the machine has disks that support it. SD cards do not.

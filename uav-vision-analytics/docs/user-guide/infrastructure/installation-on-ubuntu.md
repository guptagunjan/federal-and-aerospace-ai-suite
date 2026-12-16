<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Installation on Ubuntu

This page is the entry point for installing the Uncrewed Aerial Vehicle (UAV) Blueprint on an
Ubuntu 24.04 target using the
[Open Edge Platform (OEP) CLI Installer](https://github.com/open-edge-platform/edge-ai-libraries/tree/release-2026.3.0/frameworks/oep-installer-cli)
(`openedge-cli`), without the need for manual OS image build.

For the image-build and bootable-USB provisioning path instead, see
[Customized Image](./customized-image.md).

For more detailed information on Edge Pack, and its support for different Ubuntu versions
and hardware requirements, refer to
[Edge Pack documentation](https://docs.openedgeplatform.intel.com/2026.3/platform-software/edge-pack/index.html).

## Choose the Application to Install

Each application has its own installation guide with the prerequisites and the install and start
steps. The optional Edge Pack installation (`--edgepack`) is in the Vision Analytics guide:

- [UAV Vision Analytics](../uav-vision-analytics/installation-on-ubuntu.md): runs on the UAV host
  and performs object detection and captioning on the camera streams.
- [UAV Ground Station](../uav-ground-station/installation-on-ubuntu.md): the browser dashboard that
  connects to a UAV host. It can run on a different machine (the usual case) or on the same one.

To install the whole UAV profile (blueprint, ground station, and vision analytics) in one step:

```bash
openedge-cli install federal_and_aerospace_ai_suite_uncrewed_aerial_vehicle
```

## Related Guides

- [OEP CLI Installer README](https://github.com/open-edge-platform/edge-ai-libraries/blob/release-2026.3.0/frameworks/oep-installer-cli/README.md) — full command reference, options, and credentials handling.
- [Customized Image](./customized-image.md) — OS image build and bootable-USB provisioning path.

# -*- coding: utf-8 -*-
"""供给源适配器总注册入口（按 UPSTREAM_SOURCES.md 七大分区模块化组织）。"""
from __future__ import annotations

from supply.registry import AdapterRegistry


def build_default_registry() -> AdapterRegistry:
    """构建并注册全部可用/待解锁上游数据源适配器。"""
    from supply.adapters.sec1_radar_cardnets import register_section1
    from supply.adapters.sec2_cn_saas_supply import register_section2
    from supply.adapters.sec3_cn_cps_knowledge import register_section3
    from supply.adapters.sec4_software_saas_plr import register_section4
    from supply.adapters.sec5_ai_compute_stream import register_section5
    from supply.adapters.sec6_cloud_proxy_sms import register_section6
    from supply.adapters.sec7_gaming_gift_apis import register_section7
    from supply.adapters.aggregators_extra import register_extra_aggregators

    registry = AdapterRegistry()
    register_section1(registry)
    register_section2(registry)
    register_section3(registry)
    register_section4(registry)
    register_section5(registry)
    register_section6(registry)
    register_section7(registry)
    register_extra_aggregators(registry)
    return registry

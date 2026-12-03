# -*- coding: utf-8 -*-
"""需登录/API Key/企业KYB/或有公开预览页数据源的统一探活与凭证扩展驱动。"""
from __future__ import annotations

from typing import Any, Callable, Optional

from supply.base import BaseSourceAdapter, utc_now_iso
from supply.http_client import HttpResponse, SupplyHttpClient
from supply.protocols.html_catalog import (
    extract_generic_pricing_cards,
    extract_json_ld_products,
    extract_pricing_table_rows,
)
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer


class CredentialOrProbeAdapter(BaseSourceAdapter):
    """
    统一处理：
    1) 若 config 中已配置必需凭证且实现了 credential_fetcher，则直接调用真实认证 API；
    2) 否则对官网/公开目录页做真实 HTTP 探活（可按需启用通用定价与良性 SPA 只读渲染回退）：
       - 遇 WAF/CAPTCHA -> CHALLENGE_BLOCKED；
       - 遇网络/SSL/5xx -> UNREACHABLE；
       - HTTP 200 且 public_parser / 通用定价解析抽到有效商品 -> 返回 PARTIAL/OK；
       - 否则诚实返回 AUTH_REQUIRED 或 NO_PUBLIC_CATALOG，并写明精确解锁条件。
    """

    def __init__(
        self,
        meta: SourceMeta,
        *,
        probe_url: Optional[str] = None,
        requirements_to_unblock: str,
        default_blocker_status: FetchStatus = FetchStatus.AUTH_REQUIRED,
        credential_fetcher: Optional[
            Callable[[BaseSourceAdapter, SupplyHttpClient, dict[str, Any]], SourceFetchResult]
        ] = None,
        public_parser: Optional[
            Callable[[BaseSourceAdapter, HttpResponse, str], list[SupplyOffer]]
        ] = None,
        fallback_urls: Optional[list[str]] = None,
        allow_spa_render: bool = False,
        use_generic_pricing_fallback: bool = False,
        default_category: str = "other",
        default_currency: str = "USD",
    ) -> None:
        self.meta = meta
        self.probe_url = probe_url or meta.homepage
        self.requirements_to_unblock = requirements_to_unblock
        self.default_blocker_status = default_blocker_status
        self.credential_fetcher = credential_fetcher
        self.public_parser = public_parser
        self.fallback_urls = fallback_urls or []
        self.allow_spa_render = allow_spa_render
        self.use_generic_pricing_fallback = use_generic_pricing_fallback
        self.default_category = default_category
        self.default_currency = default_currency

    def _has_credentials(self, config: dict[str, Any]) -> bool:
        if not self.meta.auth_fields:
            return False
        return all(bool(str(config.get(field) or "").strip()) for field in self.meta.auth_fields)

    def _try_public_extract(self, resp: HttpResponse, now: str) -> list[SupplyOffer]:
        offers: list[SupplyOffer] = []
        if self.public_parser is not None:
            offers = self.public_parser(self, resp, now)
        if not offers and self.use_generic_pricing_fallback:
            page_url = resp.final_url or resp.url
            offers = extract_json_ld_products(
                self,
                resp.text,
                base_url=page_url,
                category=self.default_category,
                default_currency=self.default_currency,
                fetched_at=now,
            )
            if not offers:
                offers = extract_generic_pricing_cards(
                    self,
                    resp.text,
                    page_url=page_url,
                    category=self.default_category,
                    default_currency=self.default_currency,
                    fetched_at=now,
                )
            if not offers:
                offers = extract_pricing_table_rows(
                    self,
                    resp.text,
                    page_url=page_url,
                    category=self.default_category,
                    default_currency=self.default_currency,
                    fetched_at=now,
                )
        return offers

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        if self.credential_fetcher is not None and self._has_credentials(config):
            return self.credential_fetcher(self, client, config)

        urls = [self.probe_url] + list(self.fallback_urls)
        resp: Optional[HttpResponse] = None
        for url in urls:
            resp = client.get(url, use_proxy=self.meta.requires_proxy, auto_proxy_fallback=True)
            if resp.ok or (resp.challenge and resp.challenge.blocked):
                break

        assert resp is not None
        if not resp.ok:
            return self.result_from_http_failure(
                resp,
                requirements_to_unblock=self.requirements_to_unblock,
                method="probe_only",
            )

        used_method = "html_parse"
        active_resp = resp
        offers = self._try_public_extract(resp, now)

        if not offers and self.allow_spa_render:
            spa_resp, _ = client.render_benign_spa(
                resp.final_url or resp.url,
                use_proxy=resp.used_proxy,
                timeout_ms=12000,
            )
            if (spa_resp.challenge and spa_resp.challenge.blocked) or spa_resp.error_type == "auth_redirect":
                return self.result_from_http_failure(
                    spa_resp,
                    requirements_to_unblock=self.requirements_to_unblock,
                    method="browser_render",
                )
            if spa_resp.ok:
                active_resp = spa_resp
                used_method = "browser_render"
                offers = self._try_public_extract(spa_resp, now)

        if offers:
            return self.make_result(
                status=FetchStatus.PARTIAL if self.meta.requires_auth else FetchStatus.OK,
                offers=offers,
                is_complete_snapshot=not self.meta.requires_auth,
                method=used_method,
                used_proxy=active_resp.used_proxy,
                http_status=active_resp.status_code,
                requirements_to_unblock=self.requirements_to_unblock if self.meta.requires_auth else "",
                data_quality_notes=(
                    f"已从公开页面抓取 {len(offers)} 条展示条目；"
                    + (f"完整实时后台报价仍需：{self.requirements_to_unblock}" if self.meta.requires_auth else "")
                ),
                fetched_at=now,
            )

        return self.make_result(
            status=self.default_blocker_status,
            method="probe_only",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            blocker_type=(
                "login_or_api_key_required"
                if self.default_blocker_status == FetchStatus.AUTH_REQUIRED
                else "no_public_catalog"
            ),
            blocker_detail=(
                f"站点可达（HTTP {resp.status_code}，{resp.final_url or resp.url}），"
                + (
                    "但实时商品价格/库存目录仅对已登录/已配置 API 凭证的账户开放。"
                    if self.default_blocker_status == FetchStatus.AUTH_REQUIRED
                    else "官网仅展示品牌介绍或跳转入口，未公开可机读的标准化商品报价列表。"
                )
            ),
            requirements_to_unblock=self.requirements_to_unblock,
            fetched_at=now,
        )

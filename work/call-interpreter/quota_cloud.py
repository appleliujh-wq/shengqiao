"""Read-only Volcengine OpenAPI queries for the AST resource and account funds."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import hmac
from http.client import HTTPException
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from volc_ast import RESOURCE


class QuotaError(ValueError):
    """A safe, user-facing query error, without request headers or server echoes."""


@dataclass(frozen=True)
class QuotaAmount:
    label: str
    unit: str
    purchased: Decimal
    used: Decimal
    remaining: Decimal


_ACTIONS = {
    'ResourcePacksStatus': ('open.volcengineapi.com', 'speech_saas_prod', '2025-05-20', 'POST'),
    'QueryBalanceAcct': ('billing.volcengineapi.com', 'billing', '2022-01-01', 'GET'),
}
_BAD_DATA = '火山引擎返回的额度数据不完整，请稍后刷新。'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _signed_request(action, access, secret, data, date):
    if not access or not secret or any(not 33 <= ord(ch) <= 126 for ch in access + secret):
        raise QuotaError('请填写火山引擎访问密钥的 Access Key ID 和 Secret Access Key。')
    host, service, version, method = _ACTIONS[action]
    query = f'Action={action}&Version={version}'
    digest = sha256(data or b'').hexdigest()
    headers = {'host': host}
    if data is not None:
        headers['x-content-sha256'] = digest
    headers['x-date'] = date
    header_string = ''.join(f'{name}:{value}\n' for name, value in headers.items())
    signed = ';'.join(headers)
    canonical = '\n'.join((method, '/', query, header_string, signed, digest))
    scope = (date[:8], 'cn-beijing', service, 'request')
    string_to_sign = '\n'.join(('HMAC-SHA256', date, '/'.join(scope), sha256(canonical.encode()).hexdigest()))
    key = secret.encode()
    for field in scope:
        key = hmac.digest(key, field.encode(), 'sha256')
    signature = hmac.new(key, string_to_sign.encode(), sha256).hexdigest()
    headers['Authorization'] = (f'HMAC-SHA256 Credential={access}/{"/".join(scope)}, '
                                f'SignedHeaders={signed}, Signature={signature}')
    if data is not None:
        headers['Content-Type'] = 'application/json; charset=utf-8'
    return Request(f'https://{host}/?{query}', data=data, headers=headers, method=method)


def _api_error(status, code, action):
    if code in ('SignatureDoesNotMatch', 'InvalidAccessKey', 'InvalidAccessKeyId', 'ExpiredToken') or status == 401:
        return QuotaError('火山引擎鉴权失败，请检查查询用的 AK/SK 和电脑时间。')
    if code in ('AccessDenied', 'UnauthorizedOperation', 'Forbidden', 'AccessDeniedException') or status == 403:
        return QuotaError(f'无权查询，请检查 AK/SK 及 {action} 的只读权限。')
    if status == 429 or code in ('LimitExceeded', 'Throttling'):
        return QuotaError('查询过于频繁，请稍后刷新。')
    if action == 'ResourcePacksStatus' and (status == 400 or code == 'InvalidParameter'):
        return QuotaError('资源包查询失败，请检查项目名称及其读取权限。')
    return QuotaError(f'火山引擎查询失败（HTTP {status}），请稍后刷新。')


def _query(action, access, secret, body=None):
    data = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode() if body is not None else None
    req = _signed_request(action, access, secret, data, datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    try:
        try:
            response = build_opener(_NoRedirect()).open(req, timeout=8)
        except HTTPError as exc:
            response = exc
        with response:
            status = response.code
            raw = response.read(2_000_001)
    except (OSError, URLError, HTTPException):
        raise QuotaError('无法连接火山引擎查询服务，请检查网络后刷新。') from None
    if len(raw) > 2_000_000:
        raise QuotaError(_BAD_DATA)
    try:
        message = json.loads(raw, parse_float=Decimal)
    except (ValueError, UnicodeError):
        if status != 200:
            raise _api_error(status, '', action) from None
        raise QuotaError(_BAD_DATA) from None
    if not isinstance(message, dict):
        raise QuotaError(_BAD_DATA)
    metadata = message.get('ResponseMetadata')
    error = metadata.get('Error') if isinstance(metadata, dict) else None
    if status != 200 or error:
        raise _api_error(status, error.get('Code') if isinstance(error, dict) else '', action)
    if not isinstance(message.get('Result'), dict):
        raise QuotaError(_BAD_DATA)
    return message['Result']


def _number(value, *, signed=False):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise QuotaError(_BAD_DATA) from None
    if not result.is_finite() or (result and not -24 <= result.adjusted() <= 24) or (not signed and result < 0):
        raise QuotaError(_BAD_DATA)
    return result if result else Decimal(0)


def query_balance(access_key, secret_key):
    """Account-level AvailableBalance, in the account's settlement currency."""
    result = _query('QueryBalanceAcct', access_key, secret_key)
    return _number(result.get('AvailableBalance'), signed=True)


def _add_harvest(groups, harvest, group_name=''):
    if not isinstance(harvest, dict):
        raise QuotaError(_BAD_DATA)
    if harvest.get('ResourceID', RESOURCE) != RESOURCE:
        return
    unit, crop = harvest.get('Unit'), harvest.get('CropType')
    if not isinstance(unit, str) or not unit.strip() or not isinstance(crop, str) or not crop.strip():
        raise QuotaError(_BAD_DATA)
    label = {'input_audio_tokens': '音频输入', 'output_audio_tokens': '音频输出',
             'input_text_tokens': '文本输入', 'output_text_tokens': '文本输出',
             'tokens': 'Token 资源包', 'token': 'Token 资源包'}.get(crop, crop)
    if group_name and group_name != label:
        label = f'{group_name} · {label}'
    purchased = _number(harvest.get('PurchasedAmount'))
    used = _number(harvest.get('CurrentUsage'))
    key = (crop, label, unit)
    prior = groups.get(key, QuotaAmount(label, unit, Decimal(0), Decimal(0), Decimal(0)))
    groups[key] = QuotaAmount(label, unit, prior.purchased + purchased, prior.used + used,
                              prior.remaining + max(0, purchased - used))


def query_quota(access_key, secret_key, project='default'):
    """Return a complete project/AST prepaid snapshot, grouped by resource category and unit."""
    if not isinstance(project, str) or not project.strip():
        raise QuotaError('请填写和豆包语音 API Key 对应的项目名称。')
    body = {'ProjectName': project.strip(), 'ResourceIDs': [RESOURCE], 'Types': ['prepaid'],
            'PageSize': 10, 'PageNumber': 1}
    groups = {}
    received = 0
    previous_total = None
    seen = set()
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        page = _query('ResourcePacksStatus', access_key, secret_key, body)
        packs = page.get('Packs')
        if packs is None and page.get('TotalCount') == 0 and not page.get('TotalHarvests') and not received:
            break
        if packs is None and body['PageNumber'] == 1 and isinstance(page.get('TotalHarvests'), list):
            # Some responses expose the service's aggregate only. Never add it to pack details.
            for harvest in page['TotalHarvests']:
                _add_harvest(groups, harvest)
            break
        if not isinstance(packs, list) or page.get('PageNumber', body['PageNumber']) != body['PageNumber']:
            raise QuotaError(_BAD_DATA)
        for pack in packs:
            if not isinstance(pack, dict):
                raise QuotaError(_BAD_DATA)
            if not pack.get('ResourceID') or not pack.get('PackType'):
                raise QuotaError(_BAD_DATA)
            if pack['ResourceID'] != RESOURCE or pack['PackType'] != 'prepaid':
                continue
            state = pack.get('State')
            if not isinstance(state, str) or not state:
                raise QuotaError(_BAD_DATA)
            if state.casefold() != 'active':
                continue
            harvest = pack.get('Harvest')
            instance = pack.get('InstanceNumber')
            if instance and isinstance(harvest, dict):
                key = (instance, harvest.get('CropType'), harvest.get('Unit'))
                if key in seen:
                    raise QuotaError('资源包列表在刷新时发生了变化，请重新查询。')
                seen.add(key)
            _add_harvest(groups, harvest, pack.get('GroupName') or '')
        received += len(packs)
        total = page.get('TotalCount')
        size = page.get('PageSize', body['PageSize'])
        if type(size) is not int or size < 1:
            raise QuotaError(_BAD_DATA)
        if total is not None:
            if type(total) is not int or total < received or (previous_total is not None and previous_total != total):
                raise QuotaError(_BAD_DATA)
            previous_total = total
            if received == total:
                break
            if not packs:
                raise QuotaError(_BAD_DATA)
        elif len(packs) < size and not page.get('NextToken'):
            break
        body['PageNumber'] += 1
    else:
        raise QuotaError('资源包列表查询超时，请重新刷新。')
    return tuple(sorted(groups.values(), key=lambda row: (row.label, row.unit)))

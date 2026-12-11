import os
import sys
import logging
import datetime

import requests
from pypushdeer import PushDeer

BASE_URL = 'https://glados.cloud/api/user'
CHECKIN_URL = BASE_URL + '/checkin'
STATUS_URL = BASE_URL + '/status'
POINTS_URL = BASE_URL + '/points'
EXCHANGE_URL = BASE_URL + '/exchange'

HEADERS = {
    'referer': 'https://glados.cloud/console/checkin',
    'origin': 'https://glados.cloud',
    'content-type': 'application/json;charset=UTF-8',
}
EXCHANGE_POINTS = {'plan100': 100, 'plan200': 200, 'plan500': 500}
TIMEOUT = (10, 20)


def beijing_time(timestamp):
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.fromtimestamp(timestamp, tz).timetuple()


logging.Formatter.converter = staticmethod(beijing_time)
logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def make_request(url, method, cookie, data=None):
    headers = dict(HEADERS, cookie=cookie)
    try:
        response = requests.request(method, url, headers=headers,
                                    json=data, timeout=TIMEOUT)
        if not response.ok:
            logger.error('接口 %s 返回 HTTP %s', url, response.status_code)
            return None
        result = response.json()
        if not isinstance(result, dict):
            logger.error('接口 %s 返回异常数据结构', url)
            return None
        return result
    except (requests.RequestException, ValueError) as exc:
        logger.error('接口 %s 请求或解析失败：%s', url, type(exc).__name__)
        return None


def to_int(value):
    try:
        return int(float(value))
    except (ValueError, TypeError, OverflowError):
        return None


def checkin_and_process(cookie, plan):
    result = {'state': 'failed', 'status': '签到请求失败', 'points': 0,
              'days': '未知', 'total': '未知', 'exchange': '未兑换'}
    data = make_request(CHECKIN_URL, 'POST', cookie, {'token': 'glados.cloud'})
    if data is not None:
        message = str(data.get('message', '无消息字段'))
        if 'cloudflare' in message.lower() or 'verification failed' in message.lower():
            result['status'] = 'Cloudflare 验证失败，请在官方页面完成验证'
        elif 'Checkin! Got' in message:
            result['state'] = 'success'
            result['points'] = data.get('points', 0)
            result['status'] = '签到成功'
        elif 'Checkin Repeats!' in message:
            result['state'] = 'repeat'
            result['status'] = '今日已签到'
        else:
            result['status'] = '签到失败：' + message

    status = make_request(STATUS_URL, 'GET', cookie)
    if status is not None and isinstance(status.get('data'), dict):
        days = to_int(status['data'].get('leftDays'))
        if days is not None:
            result['days'] = str(days)

    points = make_request(POINTS_URL, 'GET', cookie)
    total = to_int(points.get('points')) if points is not None else None
    if total is not None:
        result['total'] = str(total)

    if result['state'] == 'failed':
        result['exchange'] = '签到失败，跳过兑换'
    elif total is None:
        result['exchange'] = '积分查询失败，跳过兑换'
    elif total < EXCHANGE_POINTS[plan]:
        result['exchange'] = '积分不足，未兑换：' + plan
    else:
        exchange = make_request(EXCHANGE_URL, 'POST', cookie, {'planType': plan})
        if exchange is not None and exchange.get('code') == 0:
            result['exchange'] = '兑换成功：' + plan
        else:
            result['exchange'] = '兑换失败：' + plan
    return result


def main():
    push_key = os.getenv('PUSHDEER_SENDKEY', '').strip()
    cookies = [c.strip() for c in os.getenv('GLADOS_COOKIES', '').split('&') if c.strip()]
    plan = os.getenv('GLADOS_EXCHANGE_PLAN', '').strip() or 'plan500'
    if plan not in EXCHANGE_POINTS:
        logger.warning('兑换计划无效，使用 plan500')
        plan = 'plan500'

    results = []
    for i, cookie in enumerate(cookies, 1):
        logger.info('正在处理第 %s 个账户', i)
        try:
            results.append(checkin_and_process(cookie, plan))
        except Exception as exc:
            logger.error('账户处理异常：%s', type(exc).__name__)
            results.append({'state': 'failed', 'status': '脚本异常', 'points': 0,
                            'days': '未知', 'total': '未知', 'exchange': '未兑换'})

    success = sum(r['state'] == 'success' for r in results)
    failed = sum(r['state'] == 'failed' for r in results)
    repeat = sum(r['state'] == 'repeat' for r in results)
    title = f'GLaDOS 签到：成功 {success}，失败 {failed}，重复 {repeat}'
    content = '\n'.join(
        f"账户{i}：{r['status']} | 获得积分：{r['points']} | "
        f"剩余天数：{r['days']} | 查询时总积分：{r['total']} | {r['exchange']}"
        for i, r in enumerate(results, 1))
    if not cookies:
        title = 'GLaDOS 签到失败：未配置 Cookie'
        content = '请检查 GLADOS_COOKIES。'
    logger.info('%s\n%s', title, content)

    if push_key:
        try:
            PushDeer(pushkey=push_key).send_text(title, desp=content)
        except Exception as exc:
            logger.error('推送失败：%s', type(exc).__name__)
    else:
        logger.info('未配置 PushDeer，跳过推送')

    return 1 if failed or not cookies else 0


if __name__ == '__main__':
    sys.exit(main())


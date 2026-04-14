#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Playwright 爬虫插件
使用 Playwright 进行动态页面爬取，支持浏览器可视化
"""
import asyncio
import os
import re
import time
import json
import logging
import hashlib
from urllib.parse import urljoin
from typing import Dict, Any
from datetime import datetime, timezone
import ssl
import aiohttp
from PIL import Image
import io
import traceback

# 插件版本
__version__ = "1.0.0"

# 配置日志
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

from playwright.async_api import async_playwright
from bs4 import BeautifulSoup
from markdownify import markdownify as md


async def setup_browser(playwright, is_artificial=0):
    """设置 Playwright 浏览器"""
    browser = await playwright.chromium.launch(
        headless=(is_artificial != 1),
        args=['--disable-dev-shm-usage', '--no-sandbox', '--disable-blink-features=AutomationControlled']
    )

    context_config = {
        'viewport': {'width': 1920, 'height': 1080},
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'extra_http_headers': {
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
            'Accept-Encoding': 'gzip, deflate, br',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6',
            'Cache-Control': 'max-age=0',
            'Connection': 'keep-alive',
            'DNT': '1',
            'Upgrade-Insecure-Requests': '1',
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Sec-Fetch-User': '?1',
            'Sec-Ch-Ua': '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
            'Sec-Ch-Ua-Mobile': '?0',
            'Sec-Ch-Ua-Platform': '"Windows"'
        },
        'ignore_https_errors': True,
        'java_script_enabled': True,
        'device_scale_factor': 1,
        'has_touch': False,
        'is_mobile': False,
        'locale': 'zh-CN',
        'timezone_id': 'Asia/Shanghai',
        'screen': {'width': 1920, 'height': 1080},
        'color_scheme': 'light'
    }

    context = await browser.new_context(**context_config)
    page = await context.new_page()
    return browser, context, page


def page_signature(content: str) -> str:
    """生成页面内容签名，避免直接比对整段HTML"""
    return hashlib.md5(content.encode("utf-8", errors="ignore")).hexdigest()


async def safe_get_page_content(page):
    """安全获取页面内容"""
    if page is None:
        return ""
    try:
        if page.is_closed():
            return ""
        return await page.content()
    except Exception:
        return ""


async def safe_wait_page(page, timeout=30000):
    """安全等待页面加载稳定"""
    if page is None:
        return
    try:
        if page.is_closed():
            return
        await page.wait_for_load_state('domcontentloaded', timeout=timeout)
    except Exception:
        pass
    await asyncio.sleep(1)


async def snapshot_context_pages(context):
    """记录当前 context 下所有页面的快照"""
    pages_info = []
    for p in context.pages:
        try:
            closed = p.is_closed()
        except Exception:
            closed = True

        if closed:
            continue

        try:
            url = p.url
        except Exception:
            url = ""

        content = await safe_get_page_content(p)
        pages_info.append({
            "id": id(p),
            "page": p,
            "url": url,
            "content_sig": page_signature(content) if content else ""
        })
    return pages_info


async def pick_changed_page(context, original_page, previous_pages_info, expected_keywords=None, preferred_url=None):
    """
    选择当前应该抓取的页面：
    1. 如果有新页面，优先返回新页面
    2. 如果没有新页面，但当前 context 中已存在目标页，也直接返回目标页
    3. 如果没有目标页，再判断原页面 URL 是否变化
    4. 明确忽略首页 https://www.uccb.com.cn/ 的内容变化
    """
    expected_keywords = expected_keywords or []
    current_pages = context.pages
    old_page_ids = {item['id'] for item in previous_pages_info}

    def is_target_url(page_url: str) -> bool:
        if not page_url:
            return False
        page_url_lower = page_url.lower()

        if preferred_url and preferred_url.lower() in page_url_lower:
            return True

        for keyword in expected_keywords:
            if keyword and keyword.lower() in page_url_lower:
                return True

        return False

    # 1. 先查找“新打开”的页面
    new_pages = []
    for p in reversed(current_pages):
        try:
            if p.is_closed():
                continue
            if id(p) not in old_page_ids:
                await safe_wait_page(p)
                new_pages.append(p)
        except Exception:
            continue

    if new_pages:
        for p in new_pages:
            try:
                if is_target_url(p.url):
                    return p, "new_page"
            except Exception:
                continue
        return new_pages[0], "new_page"

    # 2. 没有新页面，但 context 中已经存在目标页
    for p in reversed(current_pages):
        try:
            if p.is_closed():
                continue
            await safe_wait_page(p)
            if is_target_url(p.url):
                return p, "existing_target_page"
        except Exception:
            continue

    # 3. 没有目标页时，只允许原页面 URL 变化触发
    try:
        if original_page and not original_page.is_closed():
            await safe_wait_page(original_page)
            current_url = original_page.url

            for item in previous_pages_info:
                if item['id'] == id(original_page):
                    old_url = item['url']

                    # 忽略首页内容变化
                    if old_url == "https://www.uccb.com.cn/" and current_url == "https://www.uccb.com.cn/":
                        return None, "ignore_homepage"

                    # 只有 URL 真正变化才算
                    if current_url != old_url:
                        return original_page, "url_changed"
                    break
    except Exception:
        pass

    return None, "no_change"


async def download_image(session, img_url, save_dir, base_url):
    """下载图片并过滤小图片"""
    try:
        if not img_url.startswith('http'):
            if img_url.startswith('/'):
                img_url = urljoin(base_url, img_url)
            else:
                img_url = urljoin(f"{base_url}/", img_url)

        from urllib.parse import urlparse
        parsed_url = urlparse(img_url)
        domain = parsed_url.netloc.replace('.', '_') if parsed_url.netloc else "unknown_domain"

        img_name = img_url.split("/")[-1]
        if not img_name or '.' not in img_name:
            img_name = f"image_{hash(img_url)}.jpg"

        img_name = re.sub(r'[^\w\.\-]', '_', img_name)
        img_name = f"{domain}_{img_name}"
        save_path = os.path.join(save_dir, img_name)

        if os.path.exists(save_path):
            logger.info(f"图片已存在，跳过下载: {img_name}")
            return {
                "url": img_url,
                "filename": img_name,
                "skipped": True,
                "reason": "文件已存在",
                "dimensions": "",
                "success": False
            }

        image_data = None
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6',
            'Cache-Control': 'max-age=0',
            'Connection': 'keep-alive',
            'DNT': '1',
            'Referer': base_url,
            'Sec-Fetch-Dest': 'image',
            'Sec-Fetch-Mode': 'no-cors',
            'Sec-Fetch-Site': 'cross-site',
            'Upgrade-Insecure-Requests': '1',
            'Sec-Ch-Ua': '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
            'Sec-Ch-Ua-Mobile': '?0',
            'Sec-Ch-Ua-Platform': '"Windows"'
        }

        try:
            async with session.get(img_url, timeout=3, ssl=False, headers=headers) as response:
                if response.status == 200:
                    image_data = await response.read()
                else:
                    logger.warning(f"图片下载失败，状态码: {response.status}，直接跳过: {img_url}")
        except Exception as e:
            logger.warning(f"aiohttp 下载异常，直接跳过: {img_url}, 错误: {e}")

        if image_data:
            try:
                img_obj = Image.open(io.BytesIO(image_data))
                width, height = img_obj.size
                aspect_ratio = width / height if height > 0 else float('inf')

                if aspect_ratio > 8.0:
                    logger.info(f"跳过宽高比过大的图片: {img_name} ({width}x{height}, 宽高比: {aspect_ratio:.2f})")
                    return {
                        "url": img_url,
                        "filename": img_name,
                        "skipped": True,
                        "reason": f"宽高比过大: {aspect_ratio:.2f} > 8.0",
                        "dimensions": f"{width}x{height}",
                        "success": False
                    }

                file_size_kb = len(image_data) / 1024
                if len(image_data) < 10240:
                    logger.info(f"跳过文件大小过小的图片: {img_name} ({file_size_kb:.1f}KB)")
                    return {
                        "url": img_url,
                        "filename": img_name,
                        "skipped": True,
                        "reason": f"文件大小过小: {file_size_kb:.1f}KB < 10KB",
                        "dimensions": f"{width}x{height}",
                        "success": False
                    }

                with open(save_path, 'wb') as f:
                    f.write(image_data)

                logger.info(f"图片下载成功: {img_name} ({width}x{height}, {file_size_kb:.1f}KB)")
                return {
                    "url": img_url,
                    "filename": img_name,
                    "skipped": False,
                    "reason": "",
                    "dimensions": f"{width}x{height}",
                    "success": True
                }

            except Exception as e:
                logger.error(f"图片处理失败: {e}")
                return {
                    "url": img_url,
                    "filename": img_name,
                    "skipped": True,
                    "reason": f"处理失败: {e}",
                    "dimensions": "",
                    "success": False
                }
        else:
            logger.error(f"图片下载失败，直接跳过: {img_url}")
            return {
                "url": img_url,
                "filename": img_name,
                "skipped": True,
                "reason": "下载失败（未重试，直接跳过）",
                "dimensions": "",
                "success": False
            }
    except Exception as e:
        logger.error(f"下载图片失败 {img_url}: {e}")
        return {
            "url": img_url,
            "filename": "",
            "skipped": True,
            "reason": str(e),
            "dimensions": "",
            "success": False
        }


async def download_file(file_url, save_dir, base_url):
    """下载文件"""
    try:
        if not file_url.startswith('http'):
            if file_url.startswith('/'):
                file_url = f"{base_url}{file_url}"
            else:
                file_url = f"{base_url}/{file_url}"

        from urllib.parse import urlparse
        parsed_url = urlparse(file_url)
        domain = parsed_url.netloc.replace('.', '_') if parsed_url.netloc else "unknown_domain"

        file_name = file_url.split("/")[-1]
        if not file_name:
            file_name = f"file_{hash(file_url)}.bin"

        file_name = re.sub(r'[^\w\.\-]', '_', file_name)
        file_name = f"{domain}_{file_name}"
        save_path = os.path.join(save_dir, file_name)

        if os.path.exists(save_path):
            logger.info(f"文件已存在，跳过下载: {file_name}")
            return {
                "url": file_url,
                "filename": file_name,
                "skipped": True,
                "reason": "文件已存在",
                "success": False
            }

        import requests
        headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Referer': base_url
        }

        try:
            response = requests.get(file_url, timeout=3, stream=True, verify=False, headers=headers)
            if response.status_code == 200:
                with open(save_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)

                logger.info(f"文件下载成功: {file_name}")
                return {
                    "url": file_url,
                    "filename": file_name,
                    "skipped": False,
                    "reason": "",
                    "success": True
                }
            else:
                logger.error(f"文件下载失败，状态码: {response.status_code}，直接跳过")
                return {
                    "url": file_url,
                    "filename": file_name,
                    "skipped": True,
                    "reason": f"状态码: {response.status_code}",
                    "success": False
                }
        except Exception as request_e:
            logger.error(f"文件下载异常，直接跳过: {file_url}, 错误: {request_e}")
            return {
                "url": file_url,
                "filename": file_name,
                "skipped": True,
                "reason": f"下载异常: {request_e}",
                "success": False
            }
    except Exception as e:
        logger.error(f"下载文件失败 {file_url}: {e}")
        return {
            "url": file_url,
            "filename": "",
            "skipped": True,
            "reason": str(e),
            "success": False
        }


async def crawl_page(url, theme_data, base_dir, config=None):
    """爬取单个页面内容"""
    images_dir = os.path.join(base_dir, "images")
    documents_dir = os.path.join(base_dir, "documents")
    screenshots_dir = os.path.join(base_dir, "screenshots")
    crawl_results_dir = os.path.join(base_dir, "crawl_results")

    os.makedirs(images_dir, exist_ok=True)
    os.makedirs(documents_dir, exist_ok=True)
    os.makedirs(screenshots_dir, exist_ok=True)
    os.makedirs(crawl_results_dir, exist_ok=True)

    if config is None:
        config = {
            "max_depth": 0,
            "selector": "",
            "url_filter": "",
            "pre_add_links": []
        }

    from urllib.parse import urlparse, urlunparse, quote
    parsed_url = urlparse(url)
    base_url = urlunparse((parsed_url.scheme, parsed_url.netloc, '', '', '', ''))

    start_time = datetime.now(timezone.utc).isoformat()

    file_extensions = [
        '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.txt', '.csv',
        '.zip', '.rar', '.7z', '.tar', '.gz'
    ]

    def clean_filename(s):
        return re.sub(r'[^\w\.\-]', '_', s)

    def build_success_result(title, page_source, markdown_content, relative_screenshot_path,
                             downloaded_images, downloaded_documents, sub_links, sub_results,
                             start_time_value, end_time_value):
        execution_time = (datetime.fromisoformat(end_time_value) - datetime.fromisoformat(start_time_value)).total_seconds()
        timestamp = end_time_value
        return {
            "metadata": {
                "tool": "CommonPlaywrightCrawler",
                "version": "1.0.0",
                "json_source": "url_hierarchy_data.json",
                "url": url,
                "description": "",
                "success": True,
                "execution_time": execution_time,
                "total_pages": 1 + len(sub_results),
                "successful_pages": 1 + len([r for r in sub_results if r['success']]),
                "failed_pages": len([r for r in sub_results if not r['success']]),
                "theme_data": theme_data,
                "crawl_theme": f"路径描述：{theme_data['路径']}",
                "url_filter_keywords": None,
                "use_llm_filter": True,
                "max_depth": 1,
                "take_screenshots": True,
                "start_time": start_time_value,
                "end_time": end_time_value,
                "generation_time": end_time_value
            },
            "statistics": {
                "total_images_downloaded": len([img for img in downloaded_images if img['success']]) + sum(
                    len([i for i in r['images'] if i['success']]) for r in sub_results
                ),
                "total_links_found": len(downloaded_documents) + sum(len(r['documents']) for r in sub_results),
                "average_content_length": len(page_source),
                "pages_with_screenshots": 1 + len([r for r in sub_results if r['screenshot_path']]),
                "pages_with_images": 1 if len([img for img in downloaded_images if img['success']]) > 0 else 0,
                "llm_filtered_pages": 0,
                "total_original_links": len(sub_links),
                "total_filtered_links": len(sub_links)
            },
            "all_results": [
                {
                    "url": url,
                    "depth": 0,
                    "success": True,
                    "status_code": 200,
                    "title": title,
                    "markdown": markdown_content,
                    "html": page_source,
                    "screenshot_path": relative_screenshot_path,
                    "images": downloaded_images,
                    "links": sub_links,
                    "error": None,
                    "timestamp": timestamp,
                    "crawl_theme": f"路径描述：{theme_data['路径']}",
                    "documents": downloaded_documents,
                    "llm_filtered": False
                }
            ] + sub_results,
            "successful_results": [
                {
                    "url": url,
                    "depth": 0,
                    "success": True,
                    "status_code": 200,
                    "title": title,
                    "markdown": markdown_content,
                    "html": page_source,
                    "screenshot_path": relative_screenshot_path,
                    "images": downloaded_images,
                    "links": sub_links,
                    "error": None,
                    "timestamp": timestamp,
                    "crawl_theme": f"路径描述：{theme_data['路径']}",
                    "documents": downloaded_documents,
                    "llm_filtered": False
                }
            ] + [r for r in sub_results if r['success']],
            "failed_results": [r for r in sub_results if not r['success']]
        }

    def build_error_result(error_message, start_time_value, end_time_value):
        execution_time = (datetime.fromisoformat(end_time_value) - datetime.fromisoformat(start_time_value)).total_seconds()
        timestamp = end_time_value
        return {
            "metadata": {
                "tool": "CommonPlaywrightCrawler",
                "version": "1.0.0",
                "json_source": "url_hierarchy_data.json",
                "url": url,
                "description": "",
                "success": False,
                "execution_time": execution_time,
                "total_pages": 1,
                "successful_pages": 0,
                "failed_pages": 1,
                "theme_data": theme_data,
                "crawl_theme": f"路径描述：{theme_data['路径']}",
                "url_filter_keywords": None,
                "use_llm_filter": True,
                "max_depth": 1,
                "take_screenshots": True,
                "start_time": start_time_value,
                "end_time": end_time_value,
                "generation_time": end_time_value
            },
            "statistics": {
                "total_images_downloaded": 0,
                "total_links_found": 0,
                "average_content_length": 0,
                "pages_with_screenshots": 0,
                "pages_with_images": 0,
                "llm_filtered_pages": 0,
                "total_original_links": 0,
                "total_filtered_links": 0
            },
            "all_results": [
                {
                    "url": url,
                    "depth": 0,
                    "success": False,
                    "status_code": 0,
                    "title": "",
                    "markdown": "",
                    "html": "",
                    "screenshot_path": None,
                    "images": [],
                    "links": [],
                    "error": error_message,
                    "timestamp": timestamp,
                    "crawl_theme": f"路径描述：{theme_data['路径']}",
                    "documents": [],
                    "llm_filtered": False
                }
            ],
            "successful_results": [],
            "failed_results": [
                {
                    "url": url,
                    "depth": 0,
                    "success": False,
                    "status_code": 0,
                    "title": "",
                    "markdown": "",
                    "html": "",
                    "screenshot_path": None,
                    "images": [],
                    "links": [],
                    "error": error_message,
                    "timestamp": timestamp,
                    "crawl_theme": f"路径描述：{theme_data['路径']}",
                    "documents": [],
                    "llm_filtered": False
                }
            ]
        }

    if any(url.lower().endswith(ext) for ext in file_extensions):
        try:
            downloaded_documents = []
            doc_info = await download_file(url, documents_dir, base_url)
            downloaded_documents.append(doc_info)

            official_website = theme_data.get("官网链接", "")

            async with async_playwright() as playwright:
                browser, context, page = await setup_browser(playwright)

                if official_website:
                    logger.info(f"访问官网链接: {official_website}")
                    await page.goto(official_website, wait_until="load")
                    await page.wait_for_timeout(1500)
                    title = await page.title()
                    page_source = await page.content()
                else:
                    await page.goto("about:blank")
                    title = os.path.basename(url)
                    page_source = ""

                logger.info(f"页面标题: {title}")
                domain = parsed_url.netloc.replace('.', '_')
                ts = datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]
                screenshot_name = f"{domain}_{ts}.png"
                screenshot_path = os.path.join(screenshots_dir, screenshot_name)
                await page.screenshot(path=screenshot_path, full_page=True)
                logger.info(f"截图保存到: {screenshot_path}")

                await context.close()
                await browser.close()

                relative_screenshot_path = os.path.relpath(screenshot_path, base_dir)
                end_time = datetime.now(timezone.utc).isoformat()

                result = {
                    "metadata": {
                        "tool": "CommonPlaywrightCrawler",
                        "version": "1.0.0",
                        "json_source": "url_hierarchy_data.json",
                        "url": url,
                        "description": "",
                        "success": True,
                        "execution_time": (datetime.fromisoformat(end_time) - datetime.fromisoformat(start_time)).total_seconds(),
                        "total_pages": 1,
                        "successful_pages": 1,
                        "failed_pages": 0,
                        "theme_data": theme_data,
                        "crawl_theme": f"路径描述：{theme_data['路径']}",
                        "url_filter_keywords": None,
                        "use_llm_filter": True,
                        "max_depth": 1,
                        "take_screenshots": True,
                        "start_time": start_time,
                        "end_time": end_time,
                        "generation_time": end_time
                    },
                    "statistics": {
                        "total_images_downloaded": 0,
                        "total_links_found": len(downloaded_documents),
                        "average_content_length": len(page_source),
                        "pages_with_screenshots": 1,
                        "pages_with_images": 0,
                        "llm_filtered_pages": 0,
                        "total_original_links": 0,
                        "total_filtered_links": 0
                    },
                    "all_results": [
                        {
                            "url": url,
                            "depth": 0,
                            "success": True,
                            "status_code": 200,
                            "title": title,
                            "markdown": "",
                            "html": "",
                            "screenshot_path": relative_screenshot_path,
                            "images": [],
                            "links": [],
                            "error": None,
                            "timestamp": end_time,
                            "crawl_theme": f"路径描述：{theme_data['路径']}",
                            "documents": downloaded_documents,
                            "llm_filtered": False
                        }
                    ],
                    "successful_results": [
                        {
                            "url": url,
                            "depth": 0,
                            "success": True,
                            "status_code": 200,
                            "title": title,
                            "markdown": "",
                            "html": "",
                            "screenshot_path": relative_screenshot_path,
                            "images": [],
                            "links": [],
                            "error": None,
                            "timestamp": end_time,
                            "crawl_theme": f"路径描述：{theme_data['路径']}",
                            "documents": downloaded_documents,
                            "llm_filtered": False
                        }
                    ],
                    "failed_results": []
                }

                org_name = theme_data.get("机构名称", "未知机构")
                level1 = theme_data.get("一级列名", "未知一级")
                level2 = theme_data.get("二级列名", "未知二级")
                level3 = theme_data.get("三级列名", "未知三级")
                path = theme_data.get("路径", "未知路径")

                ts = datetime.now().strftime('%Y%m%d_%H%M%S')
                filename = f"{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{ts}.json"
                success_json_path = os.path.join(crawl_results_dir, filename)
                with open(success_json_path, 'w', encoding='utf-8') as f:
                    json.dump(result, f, ensure_ascii=False, indent=2)
                logger.info(f"爬取结果保存到: {success_json_path}")
                return result

        except Exception as e:
            logger.error(f"爬取过程中出错: {e}")
            traceback.print_exc()
            end_time = datetime.now(timezone.utc).isoformat()
            result = build_error_result(str(e), start_time, end_time)

            org_name = theme_data.get("机构名称", "未知机构")
            level1 = theme_data.get("一级列名", "未知一级")
            level2 = theme_data.get("二级列名", "未知二级")
            level3 = theme_data.get("三级列名", "未知三级")
            path = theme_data.get("路径", "未知路径")
            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            filename = f"error_{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{ts}.json"
            error_json_path = os.path.join(crawl_results_dir, filename)
            with open(error_json_path, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            logger.info(f"错误结果保存到: {error_json_path}")
            return result

    try:
        async with async_playwright() as playwright:
            browser, context, page = await setup_browser(playwright, config.get('is_artificial', 0))

            encoded_path = quote(parsed_url.path)
            encoded_url = urlunparse(parsed_url._replace(path=encoded_path))
            logger.info(f"编码后的URL: {encoded_url}")

            logger.info("等待页面加载...")
            await page.goto(encoded_url, wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)

            title = await page.title()
            logger.info(f"页面标题: {title}")

            page_source = await page.content()
            logger.info(f"页面长度: {len(page_source)} 字符")

            domain = parsed_url.netloc.replace('.', '_')
            ts = datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]
            screenshot_name = f"{domain}_{ts}.png"
            screenshot_path = os.path.join(screenshots_dir, screenshot_name)
            await page.screenshot(path=screenshot_path, full_page=True)
            logger.info(f"截图保存到: {screenshot_path}")

            soup = BeautifulSoup(page_source, 'html.parser')

            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE

            connector = aiohttp.TCPConnector(ssl=ssl_context)
            async with aiohttp.ClientSession(connector=connector) as session:
                img_count = 0
                downloaded_images = []
                for img in soup.find_all('img'):
                    img_count += 1
                    if 'src' in img.attrs:
                        img_url = img['src']
                        img_info = await download_image(session, img_url, images_dir, base_url)
                        downloaded_images.append(img_info)

                for pre_link in config.get('pre_add_links', []):
                    if isinstance(pre_link, dict) and 'img' in pre_link:
                        img_url = pre_link['img']
                        img_info = await download_image(session, img_url, images_dir, base_url)
                        downloaded_images.append(img_info)

                logger.info(f"处理图片数: {img_count}, 下载图片数: {len([img for img in downloaded_images if img['success']])}")

                file_count = 0
                downloaded_documents = []
                processed_urls = set()

                for link in soup.find_all('a'):
                    if 'href' in link.attrs:
                        file_url = urljoin(url, link['href'])
                        if file_url in processed_urls:
                            continue
                        if any(file_url.lower().endswith(ext) for ext in file_extensions):
                            processed_urls.add(file_url)
                            file_count += 1
                            doc_info = await download_file(file_url, documents_dir, base_url)
                            downloaded_documents.append(doc_info)

                logger.info(f"处理文件数: {file_count}, 下载文件数: {len([doc for doc in downloaded_documents if doc['success']])}")

            content = soup.find('body')
            if content:
                text_content = content.get_text(strip=True)
                logger.info(f"使用整个body内容，文本长度: {len(text_content)} 字符")
            else:
                content = soup
                text_content = content.get_text(strip=True)
                logger.info(f"使用整个soup内容，文本长度: {len(text_content)} 字符")

            markdown_content = md(str(content), heading_style="ATX")
            markdown_content = re.sub(r'\n{3,}', '\n\n', markdown_content).strip()
            logger.info(f"Markdown 长度: {len(markdown_content)} 字符")

            if not markdown_content:
                logger.info("Markdown 为空，尝试直接获取文本内容")
                text_content = soup.get_text(separator='\n', strip=True)
                markdown_content = text_content
                logger.info(f"直接文本长度: {len(markdown_content)} 字符")

            if len(markdown_content) < 100:
                logger.info("Markdown 内容太短，尝试使用更详细的内容提取")
                all_text = []
                for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'div', 'span']):
                    text = element.get_text(strip=True)
                    if text and len(text) > 10:
                        all_text.append(text)
                markdown_content = '\n\n'.join(all_text)
                logger.info(f"改进后 Markdown 长度: {len(markdown_content)} 字符")

            if len(markdown_content) < 100:
                logger.info("Markdown 内容仍然太短，尝试使用Playwright直接获取页面文本")
                page_text = await page.text_content("body")
                if page_text:
                    markdown_content = page_text.strip()
                    logger.info(f"Playwright获取的文本长度: {len(markdown_content)} 字符")

            markdown_content = re.sub(r'\n{3,}', '\n\n', markdown_content).strip()
            logger.info(f"最终 Markdown 长度: {len(markdown_content)} 字符")
            logger.info(f"爬取完成，图片保存到: {images_dir}")

            sub_links = []
            crawled_urls = {url}
            sub_link_urls_set = set()
            sub_dict_set = set()

            for pre_link in config.get('pre_add_links', []):
                if isinstance(pre_link, str):
                    sub_url = urljoin(url, pre_link)
                    if urlparse(sub_url).netloc == urlparse(url).netloc and sub_url not in crawled_urls and sub_url not in sub_link_urls_set:
                        sub_links.append({'url': sub_url, 'text': '预添加链接'})
                        sub_link_urls_set.add(sub_url)
                elif isinstance(pre_link, dict) and 'url' in pre_link:
                    sub_url = urljoin(url, pre_link['url'])
                    if urlparse(sub_url).netloc == urlparse(url).netloc and sub_url not in crawled_urls and pre_link not in sub_dict_set:
                        sub_links.append({
                            'url': sub_url,
                            'text': pre_link.get('text', '预添加链接'),
                            'document': pre_link.get('document', '')
                        })
                        sub_dict_set.add(pre_link)

            if config.get('selector'):
                link_container = soup.select_one(config['selector'])
                all_links = link_container.find_all('a', href=True) if link_container else []
            else:
                all_links = soup.find_all('a', href=True)

            for link in all_links:
                sub_url = link['href']
                if any(sub_url.lower().endswith(ext) for ext in ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.txt', '.zip', '.rar']):
                    continue
                sub_url = urljoin(url, sub_url)
                if config.get('url_filter') and not sub_url.startswith(config['url_filter']):
                    continue
                if urlparse(sub_url).netloc == urlparse(url).netloc and sub_url not in sub_link_urls_set:
                    sub_links.append({'url': sub_url, 'text': link.get_text(strip=True)})
                    sub_link_urls_set.add(sub_url)

            logger.info(f"找到 {len(sub_links)} 个子链接需要爬取")

            async def crawl_sub_link(active_page, sub_url, sub_text, depth, document='', is_arificial_control=False):
                sub_page = None
                sub_context = None
                try:
                    if depth != -1 and depth > config.get('max_depth', 0):
                        logger.info(f"深度 {depth} 超过最大深度 {config.get('max_depth', 0)}，停止爬取")
                        return []

                    if sub_url in crawled_urls and not is_arificial_control:
                        logger.info(f"链接 {sub_url} 已被爬取过，跳过")
                        return []

                    if not is_arificial_control:
                        crawled_urls.add(sub_url)

                    sub_downloaded_documents = []
                    if document:
                        logger.info(f"下载指定文档: {document}")
                        doc_info = await download_file(document, documents_dir, base_url)
                        sub_downloaded_documents.append(doc_info)

                    if not is_arificial_control:
                        sub_context = await browser.new_context(
                            viewport={"width": 1920, "height": 1080},
                            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                            ignore_https_errors=True
                        )
                        sub_page = await sub_context.new_page()
                    else:
                        sub_page = active_page

                    max_retries = 3
                    last_error = None
                    sub_title = ""
                    sub_page_source = ""
                    sub_soup = None

                    for retry_count in range(max_retries):
                        try:
                            if not is_arificial_control:
                                await sub_page.goto(sub_url, wait_until="domcontentloaded", timeout=60000)
                                await sub_page.wait_for_timeout(1500)
                            else:
                                await safe_wait_page(sub_page)

                            if sub_page.is_closed():
                                raise RuntimeError("当前页面已被关闭，无法继续读取内容")

                            sub_page_source = await sub_page.content()
                            logger.info(f"获取子链接 {sub_url} 的内容成功")
                            sub_soup = BeautifulSoup(sub_page_source, 'html.parser')
                            sub_title = await sub_page.title()
                            break
                        except Exception as e:
                            last_error = e
                            logger.error(f"访问子链接失败 (尝试 {retry_count + 1}/{max_retries}): {str(e)}")
                            if retry_count == max_retries - 1:
                                sub_error_result = {
                                    "url": sub_url,
                                    "depth": depth,
                                    "success": False,
                                    "status_code": 0,
                                    "title": "",
                                    "markdown": "",
                                    "html": "",
                                    "screenshot_path": "",
                                    "images": [],
                                    "links": [],
                                    "error": str(e),
                                    "timestamp": datetime.now(timezone.utc).isoformat(),
                                    "crawl_theme": f"子链接：{sub_text}",
                                    "documents": [],
                                    "llm_filtered": False
                                }
                                return [sub_error_result]
                            await asyncio.sleep(1)

                    if sub_soup is None:
                        raise RuntimeError(str(last_error) if last_error else "子页面解析失败")

                    sub_parsed_url = urlparse(sub_url)
                    sub_base_url = urlunparse((sub_parsed_url.scheme, sub_parsed_url.netloc, '', '', '', ''))

                    sub_downloaded_images = []
                    sub_images = sub_soup.find_all('img', src=True)
                    async with aiohttp.ClientSession() as session:
                        for _, img in enumerate(sub_images):
                            img_url = urljoin(sub_url, img['src'])
                            if not img_url.startswith(('http://', 'https://')):
                                continue
                            img_info = await download_image(session, img_url, images_dir, sub_base_url)
                            sub_downloaded_images.append(img_info)

                    sub_processed_urls = set()
                    sub_file_extensions = ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.txt', '.zip', '.rar']
                    sub_page_links = sub_soup.find_all('a', href=True)
                    async with aiohttp.ClientSession() as session:
                        for sub_page_link in sub_page_links:
                            sub_file_url = urljoin(sub_url, sub_page_link['href'])
                            if sub_file_url in sub_processed_urls:
                                continue
                            if any(sub_file_url.lower().endswith(ext) for ext in sub_file_extensions):
                                sub_processed_urls.add(sub_file_url)
                                sub_doc_info = await download_file(sub_file_url, documents_dir, sub_base_url)
                                sub_downloaded_documents.append(sub_doc_info)

                    sub_domain = sub_parsed_url.netloc.replace('.', '_')
                    ts = datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]
                    sub_screenshot_name = f"{sub_domain}_{ts}.png"
                    sub_screenshot_path = os.path.join(screenshots_dir, sub_screenshot_name)
                    await sub_page.screenshot(path=sub_screenshot_path, full_page=True)

                    sub_content = sub_soup.find('body') or sub_soup
                    sub_markdown_content = md(str(sub_content), heading_style="ATX")
                    sub_markdown_content = re.sub(r'\n{3,}', '\n\n', sub_markdown_content).strip()

                    if len(sub_markdown_content) < 100:
                        sub_all_text = []
                        for element in sub_soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'div', 'span']):
                            sub_elem_text = element.get_text(strip=True)
                            if sub_elem_text and len(sub_elem_text) > 10:
                                sub_all_text.append(sub_elem_text)
                        sub_markdown_content = '\n\n'.join(sub_all_text)

                    if len(sub_markdown_content) < 100:
                        sub_page_text = await sub_page.text_content("body")
                        if sub_page_text:
                            sub_markdown_content = sub_page_text.strip()

                    sub_markdown_content = re.sub(r'\n{3,}', '\n\n', sub_markdown_content).strip()

                    sub_sub_links = []
                    if not is_arificial_control:
                        if config.get('selector'):
                            sub_link_container = sub_soup.select_one(config['selector'])
                            sub_all_links = sub_link_container.find_all('a', href=True) if sub_link_container else []
                        else:
                            sub_all_links = sub_soup.find_all('a', href=True)

                        for sub_sub_link in sub_all_links:
                            sub_sub_url = sub_sub_link['href']
                            if any(sub_sub_url.lower().endswith(ext) for ext in ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.txt', '.zip', '.rar']):
                                continue
                            sub_sub_url = urljoin(sub_url, sub_sub_url)
                            if config.get('url_filter') and not sub_sub_url.startswith(config['url_filter']):
                                continue
                            if urlparse(sub_sub_url).netloc == urlparse(sub_url).netloc and sub_sub_url not in crawled_urls:
                                sub_sub_links.append({
                                    'url': sub_sub_url,
                                    'text': sub_sub_link.get_text(strip=True)
                                })

                        logger.info(f"找到 {len(sub_sub_links)} 个子子链接需要爬取")

                    sub_sub_results = []
                    for k, sub_sub_link in enumerate(sub_sub_links):
                        sub_sub_url = sub_sub_link['url']
                        sub_sub_text = sub_sub_link['text']
                        logger.info(f"\n=== 开始爬取子子链接 {k + 1}/{len(sub_sub_links)} ===")
                        logger.info(f"URL: {sub_sub_url}")
                        logger.info(f"文本: {sub_sub_text}")

                        next_depth = 1 if depth == -1 else depth + 1
                        sub_sub_result = await crawl_sub_link(sub_page, sub_sub_url, sub_sub_text, next_depth, is_arificial_control=False)
                        sub_sub_results.extend(sub_sub_result)

                    sub_relative_screenshot_path = os.path.relpath(sub_screenshot_path, base_dir)
                    sub_result = {
                        "url": sub_url,
                        "depth": depth,
                        "success": True,
                        "status_code": 200,
                        "title": sub_title,
                        "markdown": sub_markdown_content,
                        "html": sub_page_source,
                        "screenshot_path": sub_relative_screenshot_path,
                        "images": sub_downloaded_images,
                        "links": sub_sub_links,
                        "error": None,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "crawl_theme": f"子链接：{sub_text}",
                        "documents": sub_downloaded_documents,
                        "llm_filtered": False
                    }

                    all_sub_results = [sub_result]
                    all_sub_results.extend(sub_sub_results)
                    return all_sub_results

                except Exception as e:
                    logger.error(f"爬取子链接失败: {str(e)}")
                    logger.error(traceback.format_exc())
                    sub_error_result = {
                        "url": sub_url,
                        "depth": depth,
                        "success": False,
                        "status_code": 0,
                        "title": "",
                        "markdown": "",
                        "html": "",
                        "screenshot_path": "",
                        "images": [],
                        "links": [],
                        "error": str(e),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "crawl_theme": f"子链接：{sub_text}",
                        "documents": [],
                        "llm_filtered": False
                    }
                    return [sub_error_result]
                finally:
                    if not is_arificial_control:
                        try:
                            if sub_page and not sub_page.is_closed():
                                await sub_page.close()
                        except Exception:
                            pass
                        try:
                            if sub_context:
                                await sub_context.close()
                        except Exception:
                            pass

            sub_results = []
            artificial_choice = input('是否需要进行人工控制？0.是 1.否')
            artificial_count = 0

            if artificial_choice == str(1):
                logger.info('不需要进行人工处理，直接爬取主url中的所有子链接')

            while artificial_choice != str(1):
                previous_pages_info = await snapshot_context_pages(context)
                artificial_choice = input('请手动操作页面。操作完成后输入空格抓取当前变化页面，直接回车结束人工模式')

                if artificial_choice == '':
                    break

                for idx, p in enumerate(context.pages):
                    try:
                        logger.info(f"[页面{idx}] URL: {p.url}")
                    except Exception as e:
                        logger.info(f"[页面{idx}] 无法读取URL: {e}")

                target_page, change_type = await pick_changed_page(
                    context,
                    page,
                    previous_pages_info,
                    expected_keywords=[theme_data.get("三级列名", ""),
                        theme_data.get("二级列名", ""),
                        theme_data.get("一级列名", ""),
                        "service.aspx",
                        "helpinfo",
                        "searchgjs",
                        "loan.aspx"],
                    preferred_url=url
                )
                

                if target_page is None:
                    logger.info('未检测到新窗口，也未检测到原窗口内容变化，跳过本次人工抓取')
                    continue

                await safe_wait_page(target_page)

                try:
                    current_url = target_page.url
                except Exception as e:
                    logger.error(f"无法获取目标页面URL: {e}")
                    continue

                artificial_count += 1
                logger.info(f"检测到页面变化类型: {change_type}")
                logger.info(f"当前页面 URL: {current_url},这是原始{url}下的第{artificial_count}个人工跳转页面")

                sub_text = f"这是原始{url}下的第{artificial_count}个人工跳转页面"
                initial_depth = -1
                sub_document = None

                sub_link_results = await crawl_sub_link(
                    target_page,
                    current_url,
                    sub_text,
                    initial_depth,
                    sub_document,
                    is_arificial_control=True
                )

                if sub_link_results:
                    sub_results.extend(sub_link_results)

                # 如果抓到的是新窗口，后续人工操作默认跟随新窗口
                page = target_page

            logger.info(f"开始爬取主url：{url}下的所有子链接~~~~")
            for i, sub_link in enumerate(sub_links):
                sub_url = sub_link['url']
                sub_text = sub_link['text']
                sub_document = sub_link.get('document', '')
                logger.info(f"\n=== 开始爬取子链接 {i + 1}/{len(sub_links)} ===")
                logger.info(f"URL: {sub_url}")
                logger.info(f"文本: {sub_text}")
                if sub_document:
                    logger.info(f"指定文档: {sub_document}")

                is_pre_added = any(
                    (isinstance(pre_link, dict) and pre_link.get('url') == sub_link['url']) or pre_link == sub_link['url']
                    for pre_link in config.get('pre_add_links', [])
                )
                initial_depth = -1 if is_pre_added else 1
                sub_link_results = await crawl_sub_link(page, sub_url, sub_text, initial_depth, sub_document, is_arificial_control=False)
                sub_results.extend(sub_link_results)

            await context.close()
            await browser.close()

            relative_screenshot_path = os.path.relpath(screenshot_path, base_dir)
            end_time = datetime.now(timezone.utc).isoformat()
            result = build_success_result(
                title,
                page_source,
                markdown_content,
                relative_screenshot_path,
                downloaded_images,
                downloaded_documents,
                sub_links,
                sub_results,
                start_time,
                end_time
            )

            org_name = theme_data.get("机构名称", "未知机构")
            level1 = theme_data.get("一级列名", "未知一级")
            level2 = theme_data.get("二级列名", "未知二级")
            level3 = theme_data.get("三级列名", "未知三级")
            path = theme_data.get("路径", "未知路径")
            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            filename = f"{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{ts}.json"
            success_json_path = os.path.join(crawl_results_dir, filename)
            with open(success_json_path, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            logger.info(f"爬取结果保存到: {success_json_path}")
            return result

    except Exception as e:
        logger.error(f"爬取过程中出错: {e}")
        traceback.print_exc()
        end_time = datetime.now(timezone.utc).isoformat()
        result = build_error_result(str(e), start_time, end_time)

        org_name = theme_data.get("机构名称", "未知机构")
        level1 = theme_data.get("一级列名", "未知一级")
        level2 = theme_data.get("二级列名", "未知二级")
        level3 = theme_data.get("三级列名", "未知三级")
        path = theme_data.get("路径", "未知路径")
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"error_{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{ts}.json"
        error_json_path = os.path.join(crawl_results_dir, filename)
        with open(error_json_path, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        logger.info(f"错误结果保存到: {error_json_path}")
        return result


async def crawl_async(**kwargs) -> Dict[str, Any]:
    """
    异步爬取函数 - Playwright 爬虫插件的异步执行函数
    """
    logger.info("=== Playwright 爬虫插件开始执行 ===")

    try:
        url = kwargs.get('url', 'http://www.zjrcbank.com/zjnshrcb/bjfw/sfbz54/1236741/index.html')
        task_id = kwargs.get('task_id', 'unknown')
        task_name = kwargs.get('task_name', '未知任务')
        config = kwargs.get('config', {})

        logger.info(f"任务参数: 任务ID={task_id}, 任务名称={task_name}, URL={url}")

        theme_data = kwargs.get('theme_data', {
            "url": url,
            "路径": "首页>便捷服务>收费标准",
            "三级列名": "收费标准/服务价格目录",
            "二级列名": "支付结算",
            "一级列名": "个人业务",
            "官网链接": "http://www.zjrcbank.com/",
            "机构名称": "江苏紫金农村商业银行",
            "机构类型": "农村商业银行",
            "行": 98,
            "列": 7,
            "列字母": "G"
        })

        base_dir = os.path.dirname(os.path.abspath(__file__))
        start_time_perf = time.perf_counter()

        logger.info("使用 Playwright 进行爬取...")
        result = await crawl_page(url, theme_data, base_dir, config)
        execution_time = time.perf_counter() - start_time_perf

        logger.info(f"✅ 爬取完成: 耗时 {execution_time:.2f} 秒")

        result['task_id'] = task_id
        result['task_name'] = task_name

        return {
            "status": "success",
            "plugin_name": "playwright_crawler",
            "task_id": task_id,
            "task_name": task_name,
            "execution_type": "async",
            "crawl_method": "playwright",
            "execution_time": execution_time,
            "total_pages": 1,
            "processed_pages": 1,
            "crawled_data": result
        }

    except Exception as e:
        logger.error(f"Playwright 爬虫插件执行失败: {e}")
        return {
            "status": "error",
            "plugin_name": "playwright_crawler",
            "error": str(e),
            "execution_type": "async"
        }


def crawl(**kwargs) -> Dict[str, Any]:
    """同步爬取函数"""
    logger.info("=== Playwright 爬虫插件开始执行 (同步) ===")

    try:
        return asyncio.run(crawl_async(**kwargs))
    except Exception as e:
        logger.error(f"Playwright 爬虫插件执行失败: {e}")
        return {
            "status": "error",
            "plugin_name": "playwright_crawler",
            "error": str(e),
            "execution_type": "sync"
        }


if __name__ == "__main__":
    modules = [
        {
            "url": "http://www.uccb.com.cn/enterprise/service.aspx?info=aM5dY5WlFm4=",
            "路径": "",
            "三级列名": "贷款产品",
            "二级列名": "产品、业务板块（如有）",
            "一级列名": "对公业务",
            "机构名称": "乌鲁木齐银行",
            "机构类型": "城商行",
            "行": 24,
            "列": 34,
            "列字母": "AH",
            "反馈内容": "",
            "爬取深度": "",
            "config": {
                "max_depth": 0,
                "selector": "",
                "url_filter": "",
                "pre_add_links": [],
                "is_artificial": 1
            }
        }
    ]

    base_dir = os.path.dirname(os.path.abspath(__file__))
    crawl_results_dir = os.path.join(base_dir, "crawl_results")
    os.makedirs(crawl_results_dir, exist_ok=True)

    for i, module in enumerate(modules):
        logger.info(f"\n=== 开始爬取模块 {i + 1}/{len(modules)} ===")
        logger.info(f"URL: {module['url']}")
        logger.info(f"路径: {module['路径']}")

        result = crawl(
            url=module['url'],
            task_id=f"task_{i + 1}",
            task_name=f"爬取 {module['路径']}",
            theme_data=module,
            config=module.get('config', {})
        )

        logger.info(f"模块 {i + 1} 爬取完成，状态: {result.get('status', 'unknown')}")

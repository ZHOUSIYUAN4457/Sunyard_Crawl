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
from urllib.parse import urljoin
from typing import Dict, Any
from datetime import datetime, timezone
import ssl
import aiohttp
from PIL import Image
import io
import hashlib

# 插件版本
__version__ = "1.0.0"

# 配置日志
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

from playwright.async_api import async_playwright
from bs4 import BeautifulSoup
from markdownify import markdownify as md
import traceback


async def setup_browser(playwright, is_artificial=0):
    """设置 Playwright 浏览器"""
    # 启动 Chrome 浏览器
    browser = await playwright.chromium.launch(
        headless=(is_artificial != 1),
        # args=[
        #     "--no-sandbox",
        #     "--disable-extensions",
        #     "--disable-gpu",
        #     "--lang=zh-CN",
        #     "--window-size=1920,1080",
        #     "--ignore-certificate-errors",
        # ]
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

    # 创建新的上下文
    context = await browser.new_context(**context_config)

    # 添加脚本隐藏自动化特征
    # await context.add_init_script("""
    #     // 隐藏 webdriver 标志
    #     Object.defineProperty(navigator, 'webdriver', {
    #         get: () => undefined
    #     });
    # """)

    # 创建新页面
    page = await context.new_page()

    return browser, context, page


async def download_image(session, img_url, save_dir, base_url):
    """下载图片并过滤小图片"""
    try:
        # 确保 URL 完整
        if not img_url.startswith('http'):
            if img_url.startswith('/'):
                img_url = urljoin(base_url, img_url)
            else:
                img_url = urljoin(f"{base_url}/", img_url)

        # 从URL中提取域名作为前缀
        from urllib.parse import urlparse
        parsed_url = urlparse(img_url)
        domain = parsed_url.netloc.replace('.', '_') if parsed_url.netloc else "unknown_domain"

        # 生成文件名
        img_name = img_url.split("/")[-1]
        if not img_name or '.' not in img_name:
            img_name = f"image_{hash(img_url)}.jpg"

        # 确保文件名有效
        img_name = re.sub(r'[^\w\.\-]', '_', img_name)
        # 添加前缀
        img_name = f"{domain}_{img_name}"
        save_path = os.path.join(save_dir, img_name)

        # 检查文件是否已存在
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

        # 尝试下载图片（添加重试机制和完整请求头）
        image_data = None
        max_retries = 3
        retry_count = 0

        # 方法1: 使用 aiohttp 下载，添加重试和完整请求头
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

        while retry_count < max_retries:
            try:
                async with session.get(img_url, timeout=30, ssl=False, headers=headers) as response:
                    if response.status == 200:
                        image_data = await response.read()
                        break
                    else:
                        logger.warning(f"图片下载失败，状态码: {response.status}，第{retry_count+1}次重试...")
            except Exception as e:
                logger.warning(f"aiohttp 下载失败: {e}，第{retry_count+1}次重试...")
            retry_count += 1
            await asyncio.sleep(2)

        if image_data:
            # 检查图片宽高比和大小
            try:
                # 使用 PIL 打开图片数据
                img_obj = Image.open(io.BytesIO(image_data))
                width, height = img_obj.size

                # 计算宽高比
                if height > 0:
                    aspect_ratio = width / height
                else:
                    aspect_ratio = float('inf')

                # 如果宽高比大于8（放宽限制），不保存图片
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

                # 检查文件大小（10KB = 10 * 1024 = 10240字节，放宽限制）
                file_size_kb = len(image_data) / 1024
                if len(image_data) < 10240:  # 小于10KB
                    logger.info(f"跳过文件大小过小的图片: {img_name} ({file_size_kb:.1f}KB)")
                    return {
                        "url": img_url,
                        "filename": img_name,
                        "skipped": True,
                        "reason": f"文件大小过小: {file_size_kb:.1f}KB < 10KB",
                        "dimensions": f"{width}x{height}",
                        "success": False
                    }

                # 保存图片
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
            logger.error(f"图片下载失败，已重试{max_retries}次: {img_url}")
            return {
                "url": img_url,
                "filename": img_name,
                "skipped": True,
                "reason": "下载失败（已重试3次）",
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
        # 确保 URL 完整
        if not file_url.startswith('http'):
            if file_url.startswith('/'):
                file_url = f"{base_url}{file_url}"
            else:
                file_url = f"{base_url}/{file_url}"

        # 从URL中提取域名作为前缀
        from urllib.parse import urlparse
        parsed_url = urlparse(file_url)
        domain = parsed_url.netloc.replace('.', '_')

        # 生成文件名
        file_name = file_url.split("/")[-1]
        if not file_name:
            file_name = f"file_{hash(file_url)}.bin"

        # 确保文件名有效
        file_name = re.sub(r'[^\w\.\-]', '_', file_name)
        # 添加前缀
        file_name = f"{domain}_{file_name}"
        save_path = os.path.join(save_dir, file_name)

        # 检查文件是否已存在
        if os.path.exists(save_path):
            logger.info(f"文件已存在，跳过下载: {file_name}")
            return {
                "url": file_url,
                "filename": file_name,
                "skipped": True,
                "reason": "文件已存在",
                "success": False
            }

        # 下载文件，禁用SSL证书验证，添加重试机制
        import requests
        import time
        max_retries = 3
        retry_count = 0

        # 设置浏览器User-Agent头
        headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Referer': base_url
        }

        while retry_count < max_retries:
            try:
                response = requests.get(file_url, timeout=30, stream=True, verify=False, headers=headers)
                if response.status_code == 200:
                    # 保存文件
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
                    retry_count += 1
                    if retry_count >= max_retries:
                        logger.error(f"文件下载失败，状态码: {response.status_code}")
                        return {
                            "url": file_url,
                            "filename": file_name,
                            "skipped": True,
                            "reason": f"状态码: {response.status_code}",
                            "success": False
                        }
                    logger.warning(f"文件下载失败，状态码: {response.status_code}，第{retry_count}次重试...")
                    time.sleep(2)
            except Exception as retry_e:
                retry_count += 1
                if retry_count >= max_retries:
                    raise retry_e
                logger.warning(f"文件下载异常，第{retry_count}次重试: {retry_e}")
                time.sleep(2)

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
    # 保存文件和图片的目录
    images_dir = os.path.join(base_dir, "images")
    documents_dir = os.path.join(base_dir, "documents")
    screenshots_dir = os.path.join(base_dir, "screenshots")
    crawl_results_dir = os.path.join(base_dir, "crawl_results")

    # 创建目录
    os.makedirs(images_dir, exist_ok=True)
    os.makedirs(documents_dir, exist_ok=True)
    os.makedirs(screenshots_dir, exist_ok=True)
    os.makedirs(crawl_results_dir, exist_ok=True)

    # 处理配置
    if config is None:
        config = {
            "max_depth": 0,
            "selector": "",
            "url_filter": "",
            "pre_add_links": []
        }

    # 从URL中提取基础URL（域名部分）
    from urllib.parse import urlparse, urlunparse
    parsed_url = urlparse(url)
    base_url = urlunparse((parsed_url.scheme, parsed_url.netloc, '', '', '', ''))

    start_time = datetime.now(timezone.utc).isoformat()

    # 定义需要下载的文件扩展名
    file_extensions = [
        # 文档文件
        '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.txt', '.csv',
        # 压缩文件
        '.zip', '.rar', '.7z', '.tar', '.gz'
    ]

    # 检查URL是否为文件链接
    if any(url.lower().endswith(ext) for ext in file_extensions):
        try:
            # 直接下载文件，不使用 Playwright 访问页面
            downloaded_documents = []
            doc_info = await download_file(url, documents_dir, base_url)
            downloaded_documents.append(doc_info)

            # 从theme_data中获取官网链接
            official_website = theme_data.get("官网链接", "")

            # 使用 Playwright 爬取官网链接并截图
            async with async_playwright() as playwright:
                # 设置浏览器
                browser, context, page = await setup_browser(playwright)

                # 访问官网链接
                if official_website:
                    logger.info(f"访问官网链接: {official_website}")
                    await page.goto(official_website, wait_until="load")
                    # 等待页面加载完成
                    time.sleep(3)
                    # 获取页面标题
                    title = await page.title()
                    # 获取页面内容
                    page_source = await page.content()
                else:
                    # 如果没有官网链接，创建空白页面
                    await page.goto("about:blank")
                    # 使用文件名作为标题
                    title = os.path.basename(url)
                    # 页面内容为空
                    page_source = ""

                logger.info(f"页面标题: {title}")

                # 截图
                domain = parsed_url.netloc.replace('.', '_')
                # 生成时间戳作为唯一标识
                timestamp = datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]
                screenshot_name = f"{domain}_{timestamp}.png"
                screenshot_path = os.path.join(screenshots_dir, screenshot_name)
                await page.screenshot(path=screenshot_path, full_page=True)
                logger.info(f"截图保存到: {screenshot_path}")

                # 关闭浏览器
                await context.close()
                await browser.close()

                # 处理截图路径，转换为相对路径
                relative_screenshot_path = os.path.relpath(screenshot_path, base_dir)

                # 计算执行时间
                end_time = datetime.now(timezone.utc).isoformat()
                execution_time = (datetime.fromisoformat(end_time) - datetime.fromisoformat(start_time)).total_seconds()
                generation_time = end_time
                timestamp = end_time

                # 创建结果对象
                result = {
                    "metadata": {
                        "tool": "CommonPlaywrightCrawler",
                        "version": "1.0.0",
                        "json_source": "url_hierarchy_data.json",
                        "url": url,
                        "description": "",
                        "success": True,
                        "execution_time": execution_time,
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
                        "generation_time": generation_time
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
                            "timestamp": timestamp,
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
                            "timestamp": timestamp,
                            "crawl_theme": f"路径描述：{theme_data['路径']}",
                            "documents": downloaded_documents,
                            "llm_filtered": False
                        }
                    ],
                    "failed_results": []
                }

                # 生成JSON文件名
                org_name = theme_data.get("机构名称", "未知机构")
                level1 = theme_data.get("一级列名", "未知一级")
                level2 = theme_data.get("二级列名", "未知二级")
                level3 = theme_data.get("三级列名", "未知三级")
                path = theme_data.get("路径", "未知路径")

                # 清理文件名，移除特殊字符
                def clean_filename(s):
                    return re.sub(r'[^\w\.\-]', '_', s)

                timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                filename = f"{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{timestamp}.json"
                success_json_path = os.path.join(crawl_results_dir, filename)

                # 保存结果为JSON文件
                with open(success_json_path, 'w', encoding='utf-8') as f:
                    json.dump(result, f, ensure_ascii=False, indent=2)
                logger.info(f"爬取结果保存到: {success_json_path}")

                return result

        except Exception as e:
            logger.error(f"爬取过程中出错: {e}")
            import traceback
            traceback.print_exc()

            end_time = datetime.now(timezone.utc).isoformat()
            execution_time = (datetime.fromisoformat(end_time) - datetime.fromisoformat(start_time)).total_seconds()
            generation_time = end_time
            timestamp = end_time

            # 返回错误结果
            result = {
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
                    "start_time": start_time,
                    "end_time": end_time,
                    "generation_time": generation_time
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
                        "error": str(e),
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
                        "error": str(e),
                        "timestamp": timestamp,
                        "crawl_theme": f"路径描述：{theme_data['路径']}",
                        "documents": [],
                        "llm_filtered": False
                    }
                ]
            }

            # 生成JSON文件名
            org_name = theme_data.get("机构名称", "未知机构")
            level1 = theme_data.get("一级列名", "未知一级")
            level2 = theme_data.get("二级列名", "未知二级")
            level3 = theme_data.get("三级列名", "未知三级")
            path = theme_data.get("路径", "未知路径")

            # 清理文件名，移除特殊字符
            def clean_filename(s):
                return re.sub(r'[^\w\.\-]', '_', s)

            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            filename = f"error_{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{timestamp}.json"
            error_json_path = os.path.join(crawl_results_dir, filename)

            # 保存错误结果为JSON文件
            with open(error_json_path, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            logger.info(f"错误结果保存到: {error_json_path}")

            return result

    try:
        # 使用 Playwright 上下文管理器
        async with async_playwright() as playwright:
            # 设置浏览器
            browser, context, page = await setup_browser(playwright, config.get('is_artificial', 0))

            # 编码URL，处理特殊字符
            from urllib.parse import quote, urlparse, urlunparse
            parsed = urlparse(url)
            encoded_path = quote(parsed.path)
            encoded_url = urlunparse(parsed._replace(path=encoded_path))
            logger.info(f"编码后的URL: {encoded_url}")

            # 访问页面
            logger.info("等待页面加载...")
            await page.goto(encoded_url, wait_until="load")

            # 等待页面加载完成
            time.sleep(3)

            # 检查是否需要人工干预
            # if config.get('is_artificial', 0) == 1:
            #     logger.info("请在浏览器中进行人工操作，完成后按回车键继续...")
            #     input()

            # 获取页面标题
            title = await page.title()
            logger.info(f"页面标题: {title}")

            # 获取页面内容
            page_source = await page.content()

            # 处理 iframe 内容，获取所有 iframe 的渲染后 HTML
            try:
                frames = page.frames
                logger.info(f"发现 {len(frames)} 个 iframe/框架")
                for i, frame in enumerate(frames):
                    if frame != page.main_frame and frame.url:
                        logger.info(f"正在获取第 {i+1} 个 iframe 内容: {frame.url}")
                        try:
                            frame_content = await frame.content()
                            if frame_content and len(frame_content) > 100:
                                page_source += f"\n<!-- iframe {i+1}: {frame.url} -->\n{frame_content}\n<!-- end iframe {i+1} -->\n"
                                logger.info(f"第 {i+1} 个 iframe 内容长度: {len(frame_content)} 字符")
                        except Exception as frame_err:
                            logger.warning(f"获取 iframe {i+1} 内容失败: {frame_err}")
            except Exception as iframe_err:
                logger.warning(f"处理 iframe 时出错: {iframe_err}")

            # 打印页面长度
            logger.info(f"页面长度（含iframe）: {len(page_source)} 字符")

            # 截图
            domain = parsed_url.netloc.replace('.', '_')
            # 生成时间戳作为唯一标识
            timestamp = datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]
            screenshot_name = f"{domain}_{timestamp}.png"
            screenshot_path = os.path.join(screenshots_dir, screenshot_name)
            await page.screenshot(path=screenshot_path, full_page=True)
            logger.info(f"截图保存到: {screenshot_path}")

            # 使用 BeautifulSoup 解析
            soup = BeautifulSoup(page_source, 'html.parser')

            # 创建 SSL 上下文，禁用证书验证
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE

            # 创建 aiohttp ClientSession，使用自定义 SSL 上下文
            connector = aiohttp.TCPConnector(ssl=ssl_context)
            async with aiohttp.ClientSession(connector=connector) as session:
                # 处理图片
                img_count = 0
                downloaded_images = []
                for img in soup.find_all('img'):
                    img_count += 1
                    if 'src' in img.attrs:
                        img_url = img['src']
                        # 下载图片
                        img_info = await download_image(session, img_url, images_dir, base_url)
                        downloaded_images.append(img_info)

                # 处理预添加的图片链接
                for pre_link in config.get('pre_add_links', []):
                    if isinstance(pre_link, dict) and 'img' in pre_link:
                        img_url = pre_link['img']
                        # 下载图片
                        img_info = await download_image(session, img_url, images_dir, base_url)
                        downloaded_images.append(img_info)

                logger.info(
                    f"处理图片数: {img_count}, 下载图片数: {len([img for img in downloaded_images if img['success']])}")

                # 处理文件下载
                file_count = 0
                downloaded_documents = []

                # 全局已处理URL集合，避免重复下载
                processed_urls = set()

                # 1. 查找所有文件链接
                for link in soup.find_all('a'):
                    if 'href' in link.attrs:
                        file_url = link['href']
                        # 转换为绝对路径
                        file_url = urljoin(url, file_url)

                        # 避免重复处理
                        if file_url in processed_urls:
                            continue

                        # 检查是否为可下载文件
                        if any(file_url.lower().endswith(ext) for ext in file_extensions):
                            processed_urls.add(file_url)
                            file_count += 1
                            # 下载文件
                            doc_info = await download_file(file_url, documents_dir, base_url)
                            downloaded_documents.append(doc_info)

                logger.info(
                    f"处理文件数: {file_count}, 下载文件数: {len([doc for doc in downloaded_documents if doc['success']])}")

            # 提取整个页面内容，包括导航和页脚
            content = soup.find('body')
            if content:
                text_content = content.get_text(strip=True)
                logger.info(f"使用整个body内容，文本长度: {len(text_content)} 字符")
            else:
                # 如果没有body标签，使用整个soup
                content = soup
                text_content = content.get_text(strip=True)
                logger.info(f"使用整个soup内容，文本长度: {len(text_content)} 字符")

            # 转换为 Markdown
            markdown_content = md(str(content), heading_style="ATX")

            # 清理 Markdown
            # 移除多余的空行
            markdown_content = re.sub(r'\n{3,}', '\n\n', markdown_content)
            # 移除首尾空白
            markdown_content = markdown_content.strip()

            # 打印 Markdown 长度
            logger.info(f"Markdown 长度: {len(markdown_content)} 字符")

            # 如果 Markdown 为空，尝试直接从页面获取文本
            if not markdown_content:
                logger.info("Markdown 为空，尝试直接获取文本内容")
                text_content = soup.get_text(separator='\n', strip=True)
                markdown_content = text_content
                logger.info(f"直接文本长度: {len(markdown_content)} 字符")

            # 改进：如果 Markdown 太短，尝试使用更详细的内容提取
            if len(markdown_content) < 100:
                logger.info("Markdown 内容太短，尝试使用更详细的内容提取")
                # 尝试获取所有段落和标题
                all_text = []
                for element in soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'div', 'span']):
                    text = element.get_text(strip=True)
                    if text and len(text) > 10:  # 过滤太短的文本
                        all_text.append(text)
                # 组合文本
                markdown_content = '\n\n'.join(all_text)
                logger.info(f"改进后 Markdown 长度: {len(markdown_content)} 字符")

            # 进一步改进：如果仍然太短，尝试使用Playwright直接获取页面文本
            if len(markdown_content) < 100:
                logger.info("Markdown 内容仍然太短，尝试使用Playwright直接获取页面文本")
                # 使用Playwright直接获取页面文本
                page_text = await page.text_content("body")
                if page_text:
                    markdown_content = page_text.strip()
                    logger.info(f"Playwright获取的文本长度: {len(markdown_content)} 字符")

            # 清理最终的Markdown内容
            # 移除多余的空行
            markdown_content = re.sub(r'\n{3,}', '\n\n', markdown_content)
            # 移除首尾空白
            markdown_content = markdown_content.strip()

            logger.info(f"最终 Markdown 长度: {len(markdown_content)} 字符")
            logger.info(f"爬取完成，图片保存到: {images_dir}")

            # 检查是否有子链接需要爬取
            sub_links = []
            # 创建集合用于跟踪已爬取的链接
            crawled_urls = set()
            crawled_urls.add(url)
            # 创建集合用于跟踪已添加的子链接URL
            sub_link_urls_set = set()
            sub_dict_set = set()

            # 应用子链接预添加
            for pre_link in config.get('pre_add_links', []):
                if isinstance(pre_link, str):
                    sub_url = urljoin(url, pre_link)
                    if urlparse(sub_url).netloc == urlparse(
                            url).netloc and sub_url not in crawled_urls and sub_url not in sub_link_urls_set:
                        sub_links.append({
                            'url': sub_url,
                            'text': '预添加链接'
                        })
                        sub_link_urls_set.add(sub_url)
                elif isinstance(pre_link, dict) and 'url' in pre_link:
                    sub_url = urljoin(url, pre_link['url'])
                    if urlparse(sub_url).netloc == urlparse(
                            url).netloc and sub_url not in crawled_urls and pre_link not in sub_dict_set:
                        sub_links.append({
                            'url': sub_url,
                            'text': pre_link.get('text', '预添加链接'),
                            'document': pre_link.get('document', '')
                        })
                        sub_dict_set.add(pre_link)

            # 查找链接
            if config.get('selector'):
                # 使用指定选择器查找链接
                link_container = soup.select_one(config['selector'])
                if link_container:
                    all_links = link_container.find_all('a', href=True)
                else:
                    all_links = []
            else:
                # 查找所有链接
                all_links = soup.find_all('a', href=True)

            for link in all_links:
                sub_url = link['href']
                # 只处理HTML链接，过滤掉其他文件类型
                if any(sub_url.lower().endswith(ext) for ext in
                       ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.txt', '.zip', '.rar']):
                    continue
                # 转换为绝对路径
                sub_url = urljoin(url, sub_url)
                # 应用URL过滤
                if config.get('url_filter') and not sub_url.startswith(config['url_filter']):
                    continue
                # 确保是同一域名下的链接且未添加过
                if urlparse(sub_url).netloc == urlparse(url).netloc and sub_url not in sub_link_urls_set:
                    sub_links.append({
                        'url': sub_url,
                        'text': link.get_text(strip=True)
                    })
                    sub_link_urls_set.add(sub_url)

            logger.info(f"找到 {len(sub_links)} 个子链接需要爬取")

            # 定义递归爬取子链接的函数
            async def crawl_sub_link(page, sub_url, sub_text, depth, document='', is_arificial_control = False):
                """递归爬取子链接"""
                try:
                    # 检查深度是否超过最大深度（预添加链接不受限制）
                    if depth != -1 and depth > config.get('max_depth', 0):
                        logger.info(f"深度 {depth} 超过最大深度 {config.get('max_depth', 0)}，停止爬取")
                        return []

                    # 检查链接是否已被爬取过
                    if sub_url in crawled_urls and is_arificial_control == False:
                        logger.info(f"链接 {sub_url} 已被爬取过，跳过")
                        return []

                    # 将链接添加到已爬取集合
                    if artificial_choice == False:
                        crawled_urls.add(sub_url)

                    # 下载指定的文档（如果有）
                    sub_downloaded_documents = []
                    if document:
                        logger.info(f"下载指定文档: {document}")
                        doc_info = await download_file(document, documents_dir, base_url)
                        sub_downloaded_documents.append(doc_info)

                    if is_arificial_control == False:
                        # 创建新的上下文
                        sub_context = await playwright.firefox.launch_persistent_context(
                            "",
                            headless=True,
                            viewport={"width": 1920, "height": 1080},
                            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                            ignore_https_errors=True
                        )

                        # 创建新页面
                        sub_page = await sub_context.new_page()
                    else:
                        sub_page = page
                        sub_context = None
                    # 访问子链接
                    max_retries = 3
                    retry_count = 0
                    while retry_count < max_retries:
                        try:
                            if is_arificial_control == False:
                                # 使用更保守的页面加载策略
                                await sub_page.goto(sub_url, wait_until="domcontentloaded", timeout=60000)
                                # 等待页面稳定
                                await sub_page.wait_for_timeout(2000)

                            # 获取子页面内容
                            sub_page_source = await sub_page.content()

                            # 处理子页面的 iframe 内容
                            try:
                                sub_frames = sub_page.frames
                                logger.info(f"子页面发现 {len(sub_frames)} 个 iframe/框架")
                                for i, frame in enumerate(sub_frames):
                                    if frame != sub_page.main_frame and frame.url:
                                        logger.info(f"正在获取子页面第 {i+1} 个 iframe 内容: {frame.url}")
                                        try:
                                            frame_content = await frame.content()
                                            if frame_content and len(frame_content) > 100:
                                                sub_page_source += f"\n<!-- iframe {i+1}: {frame.url} -->\n{frame_content}\n<!-- end iframe {i+1} -->\n"
                                                logger.info(f"子页面第 {i+1} 个 iframe 内容长度: {len(frame_content)} 字符")
                                        except Exception as frame_err:
                                            logger.warning(f"获取子页面 iframe {i+1} 内容失败: {frame_err}")
                            except Exception as iframe_err:
                                logger.warning(f"处理子页面 iframe 时出错: {iframe_err}")

                            logger.info(f"获取子链接 {sub_url} 的内容成功（包含iframe）")
                            sub_soup = BeautifulSoup(sub_page_source, 'html.parser')

                            # 获取子页面标题
                            sub_title = await sub_page.title()
                            break
                        except Exception as e:
                            retry_count += 1
                            logger.error(f"访问子链接失败 (尝试 {retry_count}/{max_retries}): {str(e)}")
                            if retry_count >= max_retries:
                                # 关闭子页面和上下文
                                await sub_page.close()
                                await sub_context.close()
                                # 创建错误结果
                                sub_error_result = {
                                    "url": sub_url,
                                    "depth": depth,
                                    "success": False,
                                    "status_code": 0,
                                    "title": "",
                                    "markdown": "",
                                    "html": "",
                                    "md5": hashlib.md5("".encode('utf-8')).hexdigest(),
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
                            # 等待一段时间后重试
                            await asyncio.sleep(1)

                    # 从子链接URL中提取基础URL
                    sub_parsed_url = urlparse(sub_url)
                    sub_base_url = urlunparse((sub_parsed_url.scheme, sub_parsed_url.netloc, '', '', '', ''))

                    # 下载子页面图片
                    sub_downloaded_images = []
                    sub_images = sub_soup.find_all('img', src=True)
                    # 创建 aiohttp 会话
                    async with aiohttp.ClientSession() as session:
                        for img in enumerate(sub_images):
                            img_url = img[1]['src']
                            # 转换为绝对路径
                            img_url = urljoin(sub_url, img_url)

                            # 检查图片URL是否有效
                            if not img_url.startswith(('http://', 'https://')):
                                continue

                            # 下载图片
                            img_info = await download_image(session, img_url, images_dir, sub_base_url)
                            sub_downloaded_images.append(img_info)

                    # 下载子页面文件
                    # sub_downloaded_documents 已在前面初始化，用于存储指定文档
                    sub_processed_urls = set()
                    sub_file_count = 0
                    sub_file_extensions = ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.txt', '.zip', '.rar']

                    # 查找所有链接
                    sub_page_links = sub_soup.find_all('a', href=True)
                    # 创建 aiohttp 会话
                    async with aiohttp.ClientSession() as session:
                        for sub_page_link in sub_page_links:
                            if 'href' in sub_page_link.attrs:
                                sub_file_url = sub_page_link['href']
                                # 转换为绝对路径
                                sub_file_url = urljoin(sub_url, sub_file_url)

                                # 避免重复处理
                                if sub_file_url in sub_processed_urls:
                                    continue

                                # 检查是否为可下载文件
                                if any(sub_file_url.lower().endswith(ext) for ext in sub_file_extensions):
                                    sub_processed_urls.add(sub_file_url)
                                    sub_file_count += 1
                                    # 下载文件
                                    sub_doc_info = await download_file(sub_file_url, documents_dir, sub_base_url)
                                    sub_downloaded_documents.append(sub_doc_info)

                    # 子页面截图
                    sub_domain = sub_parsed_url.netloc.replace('.', '_')
                    # 生成时间戳作为唯一标识
                    timestamp = datetime.now().strftime('%Y%m%d%H%M%S%f')[:-3]
                    sub_screenshot_name = f"{sub_domain}_{timestamp}.png"
                    sub_screenshot_path = os.path.join(screenshots_dir, sub_screenshot_name)
                    await sub_page.screenshot(path=sub_screenshot_path, full_page=True)

                    # 提取子页面内容
                    sub_content = sub_soup.find('body')
                    if not sub_content:
                        sub_content = sub_soup

                    # 转换为 Markdown
                    sub_markdown_content = md(str(sub_content), heading_style="ATX")

                    # 清理 Markdown
                    sub_markdown_content = re.sub(r'\n{3,}', '\n\n', sub_markdown_content)
                    sub_markdown_content = sub_markdown_content.strip()

                    # 改进：如果 Markdown 太短，尝试使用更详细的内容提取
                    if len(sub_markdown_content) < 100:
                        sub_all_text = []
                        for element in sub_soup.find_all(['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'div', 'span']):
                            sub_elem_text = element.get_text(strip=True)
                            if sub_elem_text and len(sub_elem_text) > 10:
                                sub_all_text.append(sub_elem_text)
                        sub_markdown_content = '\n\n'.join(sub_all_text)

                    # 进一步改进：如果仍然太短，尝试使用Playwright直接获取页面文本
                    if len(sub_markdown_content) < 100:
                        sub_page_text = await sub_page.text_content("body")
                        if sub_page_text:
                            sub_markdown_content = sub_page_text.strip()

                    # 清理最终的Markdown内容
                    sub_markdown_content = re.sub(r'\n{3,}', '\n\n', sub_markdown_content)
                    sub_markdown_content = sub_markdown_content.strip()

                    # 检查是否有子子链接需要爬取
                    sub_sub_links = []

                    if is_arificial_control != True:
                        # 查找链接
                        if config.get('selector'):
                            # 使用指定选择器查找链接
                            sub_link_container = sub_soup.select_one(config['selector'])
                            if sub_link_container:
                                sub_all_links = sub_link_container.find_all('a', href=True)
                            else:
                                sub_all_links = []
                        else:
                            # 查找所有链接
                            sub_all_links = sub_soup.find_all('a', href=True)

                        for sub_sub_link in sub_all_links:
                            sub_sub_url = sub_sub_link['href']
                            # 只处理HTML链接，过滤掉其他文件类型
                            if any(sub_sub_url.lower().endswith(ext) for ext in
                                   ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.txt', '.zip', '.rar']):
                                continue
                            # 转换为绝对路径
                            sub_sub_url = urljoin(sub_url, sub_sub_url)
                            # 应用URL过滤
                            if config.get('url_filter') and not sub_sub_url.startswith(config['url_filter']):
                                continue
                            # 确保是同一域名下的链接且未被爬取过
                            if urlparse(sub_sub_url).netloc == urlparse(sub_url).netloc and sub_sub_url not in crawled_urls:
                                sub_sub_links.append({
                                    'url': sub_sub_url,
                                    'text': sub_sub_link.get_text(strip=True)
                                })

                        logger.info(f"找到 {len(sub_sub_links)} 个子子链接需要爬取")

                    # 递归爬取子子链接
                    sub_sub_results = []
                    for k, sub_sub_link in enumerate(sub_sub_links):
                        sub_sub_url = sub_sub_link['url']
                        sub_sub_text = sub_sub_link['text']
                        logger.info(f"\n=== 开始爬取子子链接 {k + 1}/{len(sub_sub_links)} ===")
                        logger.info(f"URL: {sub_sub_url}")
                        logger.info(f"文本: {sub_sub_text}")

                        # 预添加链接的子链接从深度1开始计算
                        next_depth = 1 if depth == -1 else depth + 1
                        sub_sub_result = await crawl_sub_link(sub_page, sub_sub_url, sub_sub_text, next_depth, is_arificial_control=False)
                        sub_sub_results.extend(sub_sub_result)

                    # 关闭子页面和上下文
                    if is_arificial_control == False:
                        await sub_page.close()
                        if sub_context:
                            await sub_context.close()

                    # 处理子页面截图路径，转换为相对路径
                    sub_relative_screenshot_path = os.path.relpath(sub_screenshot_path, base_dir)

                    # 创建子链接结果
                    sub_result = {
                        "url": sub_url,
                        "depth": depth,
                        "success": True,
                        "status_code": 200,
                        "title": sub_title,
                        "markdown": sub_markdown_content,
                        "html": sub_page_source,
                        "md5": hashlib.md5(sub_page_source.encode('utf-8')).hexdigest(),
                        "screenshot_path": sub_relative_screenshot_path,
                        "images": sub_downloaded_images,
                        "links": sub_sub_links,

                        "error": None,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "crawl_theme": f"子链接：{sub_text}",

                        "documents": sub_downloaded_documents,
                        "llm_filtered": False
                    }

                    # 合并当前子链接结果和所有子子链接结果
                    all_sub_results = [sub_result]
                    all_sub_results.extend(sub_sub_results)

                    return all_sub_results

                except Exception as e:
                    logger.error(f"爬取子链接失败: {str(e)}")
                    logger.error(traceback.format_exc())
                    # 创建错误结果
                    sub_error_result = {
                        "url": sub_url,
                        "depth": depth,
                        "success": False,
                        "status_code": 0,
                        "title": "",
                        "markdown": "",
                        "html": "",
                        "md5": hashlib.md5("".encode('utf-8')).hexdigest(),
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

            # 爬取子链接
            sub_results = []

            artificial_choice = input(f'是否需要进行人工控制？0.是 1.否')
            artificial_count = 0

            if artificial_choice == str(1):
                logger.info(f'不需要进行人工处理，直接爬取主url中的所有子链接')

            while artificial_choice != str(1):
                artificial_choice = input('输入空格将当前页面加入到子页面，输入回车跳转到下一个任务')

                if artificial_choice == '':
                    break
                # input('请您高抬贵手移动到下一个页面，新页面加载完成后请敲击一下空格~~~')

                # 等待页面加载完成
                await page.wait_for_load_state('load', timeout=30000)
                # 额外等待一小段时间确保页面完全稳定
                await asyncio.sleep(2)

                current_url = page.url
                artificial_count+=1
                logger.info(f"当前页面 URL: {current_url},这是原始{url}下的第{artificial_count}个人工跳转页面")
                sub_text = f"这是原始{url}下的第{artificial_count}个人工跳转页面"
                initial_depth = -1
                sub_document = None

                sub_link_results = await crawl_sub_link(page, current_url, sub_text, initial_depth, sub_document, is_arificial_control=True)

                if sub_link_results != []:
                    sub_results.extend(sub_link_results)

                # artificial_choice = input('是否还要继续下一个页面，如果是请输入0，如果不是请输入数字1~~~')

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

                # 预添加的链接不受max_depth限制，设置为-1
                is_pre_added = any(pre_link.get('url') == sub_link['url'] or pre_link == sub_link['url'] for pre_link in
                                   config.get('pre_add_links', []))
                initial_depth = -1 if is_pre_added else 1

                sub_link_results = await crawl_sub_link(page, sub_url, sub_text, initial_depth, sub_document, is_arificial_control = False)
                sub_results.extend(sub_link_results)

            # 关闭浏览器
            await context.close()
            await browser.close()

            # 处理截图路径，转换为相对路径
            relative_screenshot_path = os.path.relpath(screenshot_path, base_dir)

            # 计算执行时间
            end_time = datetime.now(timezone.utc).isoformat()
            execution_time = (datetime.fromisoformat(end_time) - datetime.fromisoformat(start_time)).total_seconds()
            generation_time = end_time
            timestamp = end_time

            # 创建结果对象
            result = {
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
                    "start_time": start_time,
                    "end_time": end_time,
                    "generation_time": generation_time
                },
                "statistics": {
                    "total_images_downloaded": len([img for img in downloaded_images if img['success']]) + sum(
                        len([i for i in r['images'] if i['success']]) for r in sub_results),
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
                                       "md5": hashlib.md5(page_source.encode('utf-8')).hexdigest(),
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
                                              "md5": hashlib.md5(page_source.encode('utf-8')).hexdigest(),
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

            # 生成JSON文件名
            org_name = theme_data.get("机构名称", "未知机构")
            level1 = theme_data.get("一级列名", "未知一级")
            level2 = theme_data.get("二级列名", "未知二级")
            level3 = theme_data.get("三级列名", "未知三级")
            path = theme_data.get("路径", "未知路径")

            # 清理文件名，移除特殊字符
            def clean_filename(s):
                return re.sub(r'[^\w\.\-]', '_', s)

            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            filename = f"{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{timestamp}.json"
            success_json_path = os.path.join(crawl_results_dir, filename)

            # 保存结果为JSON文件
            with open(success_json_path, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2)
            logger.info(f"爬取结果保存到: {success_json_path}")

            return result

    except Exception as e:
        logger.error(f"爬取过程中出错: {e}")
        import traceback
        traceback.print_exc()

        end_time = datetime.now(timezone.utc).isoformat()
        execution_time = (datetime.fromisoformat(end_time) - datetime.fromisoformat(start_time)).total_seconds()
        generation_time = end_time
        timestamp = end_time

        # 返回错误结果
        result = {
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
                "start_time": start_time,
                "end_time": end_time,
                "generation_time": generation_time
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
                    "error": str(e),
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
                    "error": str(e),
                    "timestamp": timestamp,
                    "crawl_theme": f"路径描述：{theme_data['路径']}",
                    "documents": [],
                    "llm_filtered": False
                }
            ]
        }

        # 生成JSON文件名
        org_name = theme_data.get("机构名称", "未知机构")
        level1 = theme_data.get("一级列名", "未知一级")
        level2 = theme_data.get("二级列名", "未知二级")
        level3 = theme_data.get("三级列名", "未知三级")
        path = theme_data.get("路径", "未知路径")

        # 清理文件名，移除特殊字符
        def clean_filename(s):
            return re.sub(r'[^\w\.\-]', '_', s)

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"error_{clean_filename(org_name)}-{clean_filename(level1)}-{clean_filename(level2)}-{clean_filename(level3)}-{clean_filename(path)}-{timestamp}.json"
        error_json_path = os.path.join(crawl_results_dir, filename)

        # 保存错误结果为JSON文件
        with open(error_json_path, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        logger.info(f"错误结果保存到: {error_json_path}")

        return result


async def crawl_async(**kwargs) -> Dict[str, Any]:
    """
    异步爬取函数 - Playwright 爬虫插件的异步执行函数

    Args:
        **kwargs: 任务参数，包括:
            - url: 爬取URL
            - crawl_depth: 爬取深度
            - filename: 输出文件名
            - task_id: 任务ID（可选）
            - task_name: 任务名称（可选）
            - theme_data: 主题数据
            - config: 配置参数

    Returns:
        执行结果字典
    """
    logger.info("=== Playwright 爬虫插件开始执行 ===")

    try:
        # 获取任务参数
        url = kwargs.get('url', 'http://www.zjrcbank.com/zjnshrcb/bjfw/sfbz54/1236741/index.html')
        task_id = kwargs.get('task_id', 'unknown')
        task_name = kwargs.get('task_name', '未知任务')
        config = kwargs.get('config', {})

        logger.info(f"任务参数: 任务ID={task_id}, 任务名称={task_name}, URL={url}")

        # 获取主题数据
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

        # 使用当前脚本所在目录作为基础目录
        base_dir = os.path.dirname(os.path.abspath(__file__))

        start_time = time.perf_counter()

        # 使用 Playwright 进行爬取
        logger.info("使用 Playwright 进行爬取...")
        result = await crawl_page(url, theme_data, base_dir, config)
        execution_time = time.perf_counter() - start_time

        logger.info(f"✅ 爬取完成: 耗时 {execution_time:.2f} 秒")

        # 完善爬取数据，添加任务信息
        result['task_id'] = task_id
        result['task_name'] = task_name

        # 返回结果
        result_data = {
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

        return result_data

    except Exception as e:
        logger.error(f"Playwright 爬虫插件执行失败: {e}")
        return {
            "status": "error",
            "plugin_name": "playwright_crawler",
            "error": str(e),
            "execution_type": "async"
        }


def crawl(**kwargs) -> Dict[str, Any]:
    """
    同步爬取函数 - Playwright 爬虫插件的同步执行函数

    Args:
        **kwargs: 任务参数

    Returns:
        执行结果字典
    """
    logger.info("=== Playwright 爬虫插件开始执行 (同步) ===")

    try:
        # 在同步函数中运行异步函数
        import asyncio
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
    # 当直接运行此文件时，使用同步版本
    # 定义所有模块的爬取任务
    modules = [
  {
    "url": "https://www.ncbchina.cn/website/ncb-zh/view/main/main.html",
    "路径": "[已替换]",
    "三级列名": "",
    "二级列名": "存款",
    "一级列名": "个人业务",
    "官网链接": "http://www.bankofyk.com",
    "机构名称": "营口银行",
    "机构类型": "城商行",
    "行": 49,
    "列": 22,
    "列字母": "V",
    "缺失内容": "正文：",
    "反馈内容": "爬取内容错误",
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

    # 清空之前的crawl_results目录
    base_dir = os.path.dirname(os.path.abspath(__file__))
    crawl_results_dir = os.path.join(base_dir, "crawl_results")
    if os.path.exists(crawl_results_dir):
        import shutil

        shutil.rmtree(crawl_results_dir)
    os.makedirs(crawl_results_dir, exist_ok=True)

    # 遍历所有模块，执行爬取任务
    for i, module in enumerate(modules):
        logger.info(f"\n=== 开始爬取模块 {i + 1}/{len(modules)} ===")
        logger.info(f"URL: {module['url']}")
        logger.info(f"路径: {module['路径']}")

        # 执行爬取任务
        result = crawl(
            url=module['url'],
            task_id=f"task_{i + 1}",
            task_name=f"爬取 {module['路径']}",
            theme_data=module,
            config=module.get('config', {})
        )

        logger.info(f"模块 {i + 1} 爬取完成，状态: {result.get('status', 'unknown')}")


"""
MCP服务器启动脚本
"""
import asyncio
import sys
import os
from pathlib import Path

# 添加当前目录到Python路径
current_dir = Path(__file__).parent
sys.path.insert(0, str(current_dir))

from server import create_server


async def main():
    """主函数"""
    try:
        # 注意：MCP协议要求stdio只能用于JSON-RPC通信，不能打印其他信息
        # 启动信息应该写入日志文件而不是stdout
        import logging
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler('mcp_server.log', encoding='utf-8')
            ]
        )
        logger = logging.getLogger(__name__)
        
        logger.info("正在启动本地APIs MCP服务器...")
        logger.info("支持的API:")
        logger.info("- Directus: 草稿文章获取和作者更新")
        logger.info("- Memos: 备忘录列表获取和可见性更新")
        logger.info("- MinIO: 对象上传和下载")
        
        # 创建并运行服务器
        server = create_server()
        await server.run()
        
    except KeyboardInterrupt:
        pass  # 静默处理中断
    except Exception as e:
        import logging
        logging.basicConfig(level=logging.ERROR)
        logger = logging.getLogger(__name__)
        logger.error(f"服务器启动失败: {e}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())

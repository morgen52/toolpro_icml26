"""
维护服务
定期执行维护任务，包括API规范监控、模板更新等
"""

import asyncio
import logging
from typing import Dict, Any
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

class MaintenanceService:
    """维护服务"""
    
    def __init__(self, query_processor, check_interval: int = 300):  # 5分钟检查一次
        self.query_processor = query_processor
        self.check_interval = check_interval
        self.running = False
        
    async def start(self):
        """启动维护服务"""
        if self.running:
            logger.warning("维护服务已在运行")
            return
        
        self.running = True
        logger.info("维护服务已启动")
        
        # 启动维护循环
        asyncio.create_task(self._maintenance_loop())
    
    async def stop(self):
        """停止维护服务"""
        self.running = False
        logger.info("维护服务已停止")
    
    async def _maintenance_loop(self):
        """维护循环"""
        while self.running:
            try:
                await self._perform_maintenance()
                await asyncio.sleep(self.check_interval)
            except Exception as e:
                logger.error(f"维护循环出错: {e}")
                await asyncio.sleep(60)  # 出错后等待1分钟再继续
    
    async def _perform_maintenance(self):
        """执行维护任务"""
        try:
            # 1. 执行查询处理器的维护周期
            await self.query_processor.maintenance_cycle()
            
            # 2. 检查系统健康状态
            await self._check_system_health()
            
        except Exception as e:
            logger.error(f"维护任务执行失败: {e}")
    
    async def _check_system_health(self):
        """检查系统健康状态"""
        try:
            status = await self.query_processor.get_system_status()
            
            # 检查系统是否完成初始化
            if not status.get("initialized"):
                logger.warning("系统尚未完成初始化")
            
        except Exception as e:
            logger.error(f"检查系统健康状态失败: {e}")
    
    async def force_maintenance(self):
        """强制执行维护任务"""
        logger.info("强制执行维护任务...")
        await self._perform_maintenance()
        logger.info("强制维护任务完成")
    
    def get_service_status(self) -> Dict[str, Any]:
        """获取维护服务状态"""
        return {
            "running": self.running,
            "check_interval": self.check_interval
        }

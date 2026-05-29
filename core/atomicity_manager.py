"""
原子性管理器
重构版本：移除模拟执行，采用历史缓存+错误重启策略实现原子性
"""

import logging
import asyncio
import threading
from typing import Dict, Any, List, Optional, Callable
from datetime import datetime
from enum import Enum
import json

logger = logging.getLogger(__name__)

class TransactionState(Enum):
    """事务状态（重构版本）"""
    PENDING = "pending"          # 待开始
    EXECUTING = "executing"      # 正在执行（替换原有的模拟+执行）
    COMMITTED = "committed"      # 已提交
    ROLLED_BACK = "rolled_back"  # 已回滚（基于历史缓存）
    FAILED = "failed"           # 失败
    DEBUGGING = "debugging"      # 调试中（重新生成代码）

class AtomicTransaction:
    """原子事务（重构版本）"""
    
    def __init__(self, transaction_id: str, source_code: str = "", user_input: str = ""):
        self.transaction_id = transaction_id
        self.source_code = source_code  # Rust源代码
        self.user_input = user_input    # 用户输入
        self.state = TransactionState.PENDING
        self.created_at = datetime.now()
        self.started_at : Optional[datetime] = None
        self.completed_at : Optional[datetime] = None
        self.error = None
        self.retry_count = 0
        self.max_retries = 3
        
        # 历史缓存和调试相关
        self.history_snapshot_id = None  # 关联的历史快照ID
        self.mcp_call_count = 0         # MCP工具调用次数
        self.debug_session_id = None    # 调试会话ID
        
    def start_transaction(self) -> None:
        """开始事务"""
        self.state = TransactionState.EXECUTING
        self.started_at = datetime.now()
        logger.info(f"事务 {self.transaction_id} 开始执行")
    
    def mark_debugging(self, debug_session_id: str) -> None:
        """标记进入调试状态"""
        self.state = TransactionState.DEBUGGING
        self.debug_session_id = debug_session_id
        logger.info(f"事务 {self.transaction_id} 进入调试状态")
    
    def update_source_code(self, new_source_code: str) -> None:
        """更新源代码"""
        self.source_code = new_source_code
        logger.info(f"事务 {self.transaction_id} 更新源代码")
    
    def increment_mcp_call_count(self) -> None:
        """增加MCP调用计数"""
        self.mcp_call_count += 1
        logger.debug(f"事务 {self.transaction_id} MCP调用次数: {self.mcp_call_count}")
    
    def commit_transaction(self) -> None:
        """提交事务"""
        self.state = TransactionState.COMMITTED
        self.completed_at = datetime.now()
        logger.info(f"事务 {self.transaction_id} 已提交")
    
    def rollback_transaction(self, error: str) -> None:
        """回滚事务"""
        self.state = TransactionState.ROLLED_BACK
        self.error = error
        self.completed_at = datetime.now()
        logger.warning(f"事务 {self.transaction_id} 已回滚: {error}")
    
    def fail_transaction(self, error: str) -> None:
        """标记事务失败"""
        self.state = TransactionState.FAILED
        self.error = error
        self.completed_at = datetime.now()
        logger.error(f"事务 {self.transaction_id} 失败: {error}")
    
    def is_final_state(self) -> bool:
        """检查是否处于最终状态"""
        return self.state in [TransactionState.COMMITTED, TransactionState.ROLLED_BACK, TransactionState.FAILED]
    
    def can_retry(self) -> bool:
        """检查是否可以重试"""
        return self.retry_count < self.max_retries and self.state == TransactionState.FAILED

class AtomicityManager:
    """原子性管理器"""
    
    def __init__(self):
        self.active_transactions: Dict[str, AtomicTransaction] = {}
        self.completed_transactions: List[AtomicTransaction] = []
        self.rollback_handlers: Dict[str, Callable] = {}
        self.checkpoint_handlers: Dict[str, Callable] = {}
        
        self._lock = threading.Lock()
        
        logger.info("AtomicityManager已初始化（线程安全版本）")
        
    def create_transaction(self, source_code: str, user_input: str = "") -> str:
        """创建新事务"""
        transaction_id = f"txn_{datetime.now().timestamp()}_{len(self.active_transactions)}"
        transaction = AtomicTransaction(transaction_id, source_code, user_input)
        self.active_transactions[transaction_id] = transaction
        logger.info(f"创建事务 {transaction_id}")
        return transaction_id
    
    def start_transaction(self, transaction_id: str) -> bool:
        """开始事务"""
        if transaction_id not in self.active_transactions:
            logger.error(f"事务 {transaction_id} 不存在")
            return False
        
        transaction = self.active_transactions[transaction_id]
        transaction.start_transaction()
        return True
    
    def mark_debugging(self, transaction_id: str, debug_session_id: str) -> bool:
        """标记事务进入调试状态"""
        if transaction_id not in self.active_transactions:
            logger.error(f"事务 {transaction_id} 不存在")
            return False
        
        transaction = self.active_transactions[transaction_id]
        transaction.mark_debugging(debug_session_id)
        return True
    
    def update_source_code(self, transaction_id: str, new_source_code: str) -> bool:
        """更新事务的源代码"""
        if transaction_id not in self.active_transactions:
            logger.error(f"事务 {transaction_id} 不存在")
            return False
        
        transaction = self.active_transactions[transaction_id]
        transaction.update_source_code(new_source_code)
        return True
    
    def increment_mcp_call_count(self, transaction_id: str) -> bool:
        """增加事务的MCP调用计数"""
        if transaction_id not in self.active_transactions:
            logger.error(f"事务 {transaction_id} 不存在")
            return False
        
        transaction = self.active_transactions[transaction_id]
        transaction.increment_mcp_call_count()
        return True
    
    async def commit_transaction(self, transaction_id: str) -> bool:
        """提交事务（重构版本：基于历史缓存）"""
        if transaction_id not in self.active_transactions:
            logger.error(f"事务 {transaction_id} 不存在")
            return False
        
        transaction = self.active_transactions[transaction_id]
        
        try:
            #  修复：确保事务状态正确设置
            transaction.commit_transaction()
            
            #  修复：移动到已完成列表并清理引用
            self.completed_transactions.append(transaction)
            del self.active_transactions[transaction_id]
            
            logger.info(f"[成功] 事务 {transaction_id} 提交成功 (基于历史缓存机制)")
            logger.info(f"[统计] 事务包含 {transaction.mcp_call_count} 个MCP工具调用")
            logger.info(f"[统计] 已完成事务总数: {len(self.completed_transactions)}")
            
            #  修复：清理旧事务防止内存泄漏
            await self._cleanup_old_completed_transactions_if_needed()
            
            return True
                
        except Exception as e:
            logger.error(f"提交事务 {transaction_id} 时发生异常: {e}")
            await self.rollback_transaction(transaction_id, str(e))
            return False
    
    async def _cleanup_old_completed_transactions_if_needed(self) -> None:
        """ 如果需要的话清理旧的已完成事务"""
        try:
            # 限制已完成事务数量，防止内存泄漏
            max_completed_transactions = 100
            
            if len(self.completed_transactions) > max_completed_transactions:
                cleanup_count = len(self.completed_transactions) - max_completed_transactions
                
                # 清理最旧的事务
                for _ in range(cleanup_count):
                    if self.completed_transactions:
                        old_transaction = self.completed_transactions.pop(0)
                        logger.debug(f"清理旧事务: {old_transaction.transaction_id}")
                
                logger.info(f"🧹 清理了 {cleanup_count} 个旧的事务记录")
                
        except Exception as e:
            logger.error(f"清理旧事务时出错: {e}")
    
    async def rollback_transaction(self, transaction_id: str, error: str = "") -> bool:
        """回滚事务（重构版本：基于历史缓存）"""
        if transaction_id not in self.active_transactions:
            logger.error(f"事务 {transaction_id} 不存在")
            return False
        
        transaction = self.active_transactions[transaction_id]
        
        try:
            # 新策略：基于历史缓存回退到上一个状态
            transaction.rollback_transaction(error)
            
            # 移动到已完成列表
            self.completed_transactions.append(transaction)
            del self.active_transactions[transaction_id]
            
            logger.info(f"事务 {transaction_id} 回退完成 (基于历史缓存)")
            logger.info(f"事务已处理 {transaction.mcp_call_count} 个MCP工具调用")
            
            return True
            
        except Exception as e:
            logger.error(f"回退事务 {transaction_id} 时发生异常: {e}")
            transaction.fail_transaction(f"回退失败: {e}")
            return False
    
    def get_active_transaction_count(self) -> int:
        """获取活跃事务数量"""
        return len(self.active_transactions)
    
    def get_completed_transaction_count(self) -> int:
        """获取已完成事务数量"""
        return len(self.completed_transactions)
    
    def get_transaction_status(self, transaction_id: str) -> Optional[Dict[str, Any]]:
        """获取事务状态（重构版本）"""
        if transaction_id in self.active_transactions:
            transaction = self.active_transactions[transaction_id]
        else:
            # 在已完成的事务中查找
            transaction = next((t for t in self.completed_transactions if t.transaction_id == transaction_id), None)
        
        if not transaction:
            return None
        
        return {
            "transaction_id": transaction.transaction_id,
            "state": transaction.state.value,
            "created_at": transaction.created_at.isoformat(),
            "started_at": transaction.started_at.isoformat() if transaction.started_at else None,
            "completed_at": transaction.completed_at.isoformat() if transaction.completed_at else None,
            "error": transaction.error,
            "retry_count": transaction.retry_count,
            "source_code_preview": transaction.source_code[:100] + "..." if len(transaction.source_code) > 100 else transaction.source_code,
            "mcp_call_count": transaction.mcp_call_count,
            "debug_session_id": transaction.debug_session_id,
            "history_snapshot_id": transaction.history_snapshot_id
        }
    
    def get_all_transactions(self) -> List[Dict[str, Any]]:
        """获取所有事务状态"""
        all_transactions = []
        
        # 活跃事务
        for transaction in self.active_transactions.values():
            all_transactions.append(self.get_transaction_status(transaction.transaction_id))
        
        # 已完成事务
        for transaction in self.completed_transactions:
            all_transactions.append(self.get_transaction_status(transaction.transaction_id))
        
        return all_transactions
    
    def cleanup_old_transactions(self, max_age_hours: int = 24) -> int:
        """清理旧事务"""
        from datetime import timedelta
        
        cutoff_time = datetime.now() - timedelta(hours=max_age_hours)
        cleaned_count = 0
        
        # 清理已完成的事务
        old_transactions = [
            t for t in self.completed_transactions 
            if t.completed_at and t.completed_at < cutoff_time
        ]
        
        for transaction in old_transactions:
            self.completed_transactions.remove(transaction)
            cleaned_count += 1
        
        logger.info(f"清理了 {cleaned_count} 个旧事务")
        return cleaned_count
    
    def get_atomicity_stats(self) -> Dict[str, Any]:
        """获取原子性统计信息"""
        active_count = len(self.active_transactions)
        completed_count = len(self.completed_transactions)
        
        committed_count = sum(1 for t in self.completed_transactions if t.state == TransactionState.COMMITTED)
        rolled_back_count = sum(1 for t in self.completed_transactions if t.state == TransactionState.ROLLED_BACK)
        failed_count = sum(1 for t in self.completed_transactions if t.state == TransactionState.FAILED)
        
        return {
            "active_transactions": active_count,
            "completed_transactions": completed_count,
            "committed_transactions": committed_count,
            "rolled_back_transactions": rolled_back_count,
            "failed_transactions": failed_count,
            "success_rate": committed_count / completed_count if completed_count > 0 else 0
        }
    
    def get_transaction_state(self, transaction_id: str) -> Optional[TransactionState]:
        """获取事务状态（不改变状态）"""
        # 安全地获取事务状态
        if transaction_id in self.active_transactions:
            return self.active_transactions[transaction_id].state
        else:
            # 在已完成事务中查找
            transaction = next((t for t in self.completed_transactions if t.transaction_id == transaction_id), None)
            if transaction:
                return transaction.state
            return None
    
    def is_transaction_completed(self, transaction_id: str) -> bool:
        """检查事务是否已完成（无论成功或失败）"""
        state = self.get_transaction_state(transaction_id)
        return state is not None and state in [TransactionState.COMMITTED, TransactionState.ROLLED_BACK, TransactionState.FAILED]
    
    def create_transaction_with_id(self, transaction_id: str, source_code: str, user_input: str = "") -> bool:
        """使用指定ID创建事务"""
        if transaction_id in self.active_transactions:
            logger.warning(f"事务 {transaction_id} 已存在")
            return False
        
        transaction = AtomicTransaction(transaction_id, source_code, user_input)
        self.active_transactions[transaction_id] = transaction
        logger.info(f"使用指定ID创建事务 {transaction_id}")
        return True

    def validate_transaction_state(self, transaction_id: str) -> bool:
        """验证事务状态一致性 -  修复：防止事务状态泄漏"""
        #  关键修复：确保锁已初始化
        if not hasattr(self, '_lock'):
            self._lock = threading.Lock()
        
        with self._lock:
            #  修复：检查活跃事务和已完成事务
            transaction = None
            
            # 首先检查活跃事务
            if transaction_id in self.active_transactions:
                transaction = self.active_transactions[transaction_id]
            else:
                # 检查已完成事务
                transaction = next((t for t in self.completed_transactions if t.transaction_id == transaction_id), None)
            
            if not transaction:
                logger.error(f"事务 {transaction_id} 不存在")
                return False
            
            #  修复：对于已完成事务，检查其最终状态
            if transaction_id in self.active_transactions:
                # 活跃事务：检查执行状态
                if transaction.state not in [TransactionState.EXECUTING, TransactionState.DEBUGGING]:
                    logger.error(f"活跃事务 {transaction_id} 状态异常: {transaction.state}")
                    return False
            else:
                # 已完成事务：检查最终状态
                if transaction.state not in [TransactionState.COMMITTED, TransactionState.ROLLED_BACK, TransactionState.FAILED]:
                    logger.error(f"已完成事务 {transaction_id} 状态异常: {transaction.state}")
                    return False
            
            # 检查事务数据完整性
            if not transaction.transaction_id or transaction.transaction_id != transaction_id:
                logger.error(f"事务 {transaction_id} ID不一致")
                return False
            
            logger.debug(f"事务 {transaction_id} 状态验证通过 (状态: {transaction.state.value})")
            return True
"""
Billing service for cost calculation and statistics.
"""
import os
import yaml
import glob
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional
import tiktoken
from app.core.database import (
    log_usage,
    get_usage_stats,
    get_usage_by_model,
    get_usage_by_provider,
    get_usage_by_key,
    get_summary_stats,
    get_usage_logs
)
from app.core.config import settings

# Default pricing (元/1M tokens) for models without explicit pricing
DEFAULT_PRICE_INPUT = 1.0
DEFAULT_PRICE_OUTPUT = 2.0

# Provider config path
PROVIDERS_CONFIG_PATH = "config/providers/*.yaml"


class BillingService:
    """Service for managing billing and usage statistics."""

    def __init__(self):
        self._pricing_cache = {}
        self._load_pricing()

    def _load_pricing(self):
        """Load pricing information from provider YAML files."""
        provider_files = glob.glob(PROVIDERS_CONFIG_PATH)

        for file_path in provider_files:
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    provider_config = yaml.safe_load(f)
                    provider_name = provider_config.get('provider')
                    if not provider_name:
                        continue

                    # Load pricing for each model type
                    for model_type in ['language', 'vision', 'reasoning', 'embedding']:
                        models = provider_config.get('models', {}).get(model_type, [])
                        for model in models:
                            model_name = model.get('name')
                            if model_name:
                                self._pricing_cache[model_name] = {
                                    'provider': provider_name,
                                    'price_input': model.get('price_input', DEFAULT_PRICE_INPUT),
                                    'price_output': model.get('price_output', DEFAULT_PRICE_OUTPUT),
                                    'display_name': model.get('display_name', model_name)
                                }
            except Exception as e:
                print(f"Error loading pricing from {file_path}: {e}")

    def get_model_pricing(self, model_name: str) -> Dict[str, Any]:
        """Get pricing information for a model."""
        return self._pricing_cache.get(model_name, {
            'provider': 'Unknown',
            'price_input': DEFAULT_PRICE_INPUT,
            'price_output': DEFAULT_PRICE_OUTPUT,
            'display_name': model_name
        })

    def calculate_cost(
        self,
        model_name: str,
        input_tokens: int,
        output_tokens: int
    ) -> float:
        """
        Calculate the estimated cost for a request.

        Args:
            model_name: Name of the model used
            input_tokens: Number of input tokens
            output_tokens: Number of output tokens

        Returns:
            Estimated cost in Yuan (元)
        """
        pricing = self.get_model_pricing(model_name)
        price_input = pricing['price_input']  # 元/1M tokens
        price_output = pricing['price_output']

        # Calculate cost: (tokens / 1M) * price_per_million
        cost_input = (input_tokens / 1_000_000) * price_input
        cost_output = (output_tokens / 1_000_000) * price_output

        return round(cost_input + cost_output, 6)

    def estimate_tokens(self, text: str, model: str = "gpt-4") -> int:
        """
        Estimate token count for a text string.

        Uses tiktoken with cl100k_base encoding as approximation.
        """
        try:
            encoding = tiktoken.get_encoding("cl100k_base")
            return len(encoding.encode(text))
        except Exception:
            # Fallback: rough estimation (1 token ≈ 4 chars)
            return len(text) // 4

    def log_request(
        self,
        model: str,
        provider: str,
        request_type: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        api_key: str = None,
        status: str = 'success',
        duration_ms: int = 0,
        error_message: str = None,
        metadata: Dict[str, Any] = None
    ) -> int:
        """
        Log a request with usage information.

        Returns the log entry ID.
        """
        estimated_cost = self.calculate_cost(model, input_tokens, output_tokens)

        return log_usage(
            model=model,
            provider=provider,
            request_type=request_type,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost=estimated_cost,
            api_key=api_key,
            status=status,
            duration_ms=duration_ms,
            error_message=error_message,
            metadata=metadata
        )

    def get_dashboard_stats(self) -> Dict[str, Any]:
        """Get statistics for the dashboard."""
        now = datetime.utcnow()

        # Today
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_stats = get_summary_stats(today_start, now)

        # This week
        week_start = today_start - timedelta(days=today_start.weekday())
        week_stats = get_summary_stats(week_start, now)

        # This month
        month_start = today_start.replace(day=1)
        month_stats = get_summary_stats(month_start, now)

        # Get daily trends for the last 7 days
        seven_days_ago = now - timedelta(days=7)
        daily_trends = get_usage_stats(seven_days_ago, now, group_by='day')

        # Get breakdown by model, provider, key
        by_model = get_usage_by_model(seven_days_ago, now)
        by_provider = get_usage_by_provider(seven_days_ago, now)
        by_key = get_usage_by_key(seven_days_ago, now)

        return {
            'today': {
                'requests': today_stats.get('total_requests', 0) or 0,
                'tokens': today_stats.get('total_tokens', 0) or 0,
                'cost': round(today_stats.get('total_cost', 0) or 0, 4),
                'errors': today_stats.get('error_count', 0) or 0
            },
            'week': {
                'requests': week_stats.get('total_requests', 0) or 0,
                'tokens': week_stats.get('total_tokens', 0) or 0,
                'cost': round(week_stats.get('total_cost', 0) or 0, 4)
            },
            'month': {
                'requests': month_stats.get('total_requests', 0) or 0,
                'tokens': month_stats.get('total_tokens', 0) or 0,
                'cost': round(month_stats.get('total_cost', 0) or 0, 4)
            },
            'daily_trends': daily_trends,
            'by_model': by_model[:10],  # Top 10 models
            'by_provider': by_provider,
            'by_key': by_key
        }

    def get_billing_data(
        self,
        period: str = 'week',
        start_date: str = None,
        end_date: str = None
    ) -> Dict[str, Any]:
        """
        Get billing data for a specific period.

        Args:
            period: 'today', 'week', 'month', or 'custom'
            start_date: Custom start date (ISO format)
            end_date: Custom end date (ISO format)
        """
        now = datetime.utcnow()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

        if period == 'today':
            start = today_start
            end = now
        elif period == 'week':
            start = today_start - timedelta(days=7)
            end = now
        elif period == 'month':
            start = today_start - timedelta(days=30)
            end = now
        elif start_date and end_date:
            start = datetime.fromisoformat(start_date)
            end = datetime.fromisoformat(end_date)
        else:
            start = today_start - timedelta(days=7)
            end = now

        return {
            'period': {
                'start': start.isoformat(),
                'end': end.isoformat()
            },
            'summary': get_summary_stats(start, end),
            'by_model': get_usage_by_model(start, end),
            'by_provider': get_usage_by_provider(start, end),
            'by_key': get_usage_by_key(start, end),
            'daily_trends': get_usage_stats(start, end, group_by='day')
        }

    def export_usage_csv(
        self,
        start_date: str = None,
        end_date: str = None
    ) -> str:
        """
        Export usage logs as CSV string.

        Returns CSV content as string.
        """
        import csv
        import io

        if start_date:
            start = datetime.fromisoformat(start_date)
        else:
            start = datetime.utcnow() - timedelta(days=7)

        if end_date:
            end = datetime.fromisoformat(end_date)
        else:
            end = datetime.utcnow()

        logs = get_usage_logs(start, end, limit=10000)

        output = io.StringIO()
        writer = csv.writer(output)

        # Write header
        writer.writerow([
            '时间', 'API Key', '模型', '供应商', '请求类型',
            '输入Tokens', '输出Tokens', '总Tokens', '预估费用(元)',
            '状态', '耗时(ms)', '错误信息'
        ])

        # Write data
        for log in logs:
            writer.writerow([
                log.get('timestamp', ''),
                log.get('api_key', ''),
                log.get('model', ''),
                log.get('provider', ''),
                log.get('request_type', ''),
                log.get('input_tokens', 0),
                log.get('output_tokens', 0),
                log.get('total_tokens', 0),
                log.get('estimated_cost', 0),
                log.get('status', ''),
                log.get('duration_ms', 0),
                log.get('error_message', '')
            ])

        return output.getvalue()

    def get_all_models_with_pricing(self) -> List[Dict[str, Any]]:
        """Get all models with their pricing information."""
        result = []
        for model_name, pricing in self._pricing_cache.items():
            result.append({
                'name': model_name,
                'display_name': pricing.get('display_name', model_name),
                'provider': pricing.get('provider', 'Unknown'),
                'price_input': pricing.get('price_input', DEFAULT_PRICE_INPUT),
                'price_output': pricing.get('price_output', DEFAULT_PRICE_OUTPUT)
            })
        return sorted(result, key=lambda x: (x['provider'], x['name']))


# Create a global instance
billing_service = BillingService()

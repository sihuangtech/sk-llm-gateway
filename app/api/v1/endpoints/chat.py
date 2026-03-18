from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from app.core.model_manager import model_manager
from app.services.billing import billing_service
from app.schemas.chat import ChatRequest
import asyncio
import time

router = APIRouter()

async def stream_generator(stream, model: str, provider: str, input_tokens: int):
    """将OpenAI的流式响应转换为FastAPI的生成器，并统计使用量"""
    output_tokens = 0
    status = 'success'
    error_message = None
    start_time = time.time()

    try:
        for chunk in stream:
            content = chunk.choices[0].delta.content
            if content:
                output_tokens += len(content) // 4  # 粗略估算: 1 token ≈ 4 chars
                yield content
                await asyncio.sleep(0.01)  # 防止事件过于密集
    except Exception as e:
        status = 'error'
        error_message = str(e)
        print(f"流式响应出错: {e}")
        yield "抱歉，处理流式响应时发生错误。"
    finally:
        # 记录使用情况
        duration_ms = int((time.time() - start_time) * 1000)
        try:
            billing_service.log_request(
                model=model,
                provider=provider,
                request_type='chat',
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                status=status,
                duration_ms=duration_ms,
                error_message=error_message
            )
        except Exception as log_error:
            print(f"记录使用日志失败: {log_error}")


def estimate_input_tokens(messages: list) -> int:
    """估算输入消息的token数量"""
    total = 0
    for msg in messages:
        content = msg.get('content', '')
        if isinstance(content, str):
            total += billing_service.estimate_tokens(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get('type') == 'text':
                    total += billing_service.estimate_tokens(item.get('text', ''))
    return total


@router.post("/chat/completions", summary="AI对话接口")
async def chat_completions(request: ChatRequest):
    """接收用户的对话请求，并以流式返回AI的回答。"""
    client = model_manager.get_active_client('language')
    if not client:
        raise HTTPException(status_code=503, detail="当前没有可用的语言模型服务，请在后台管理界面配置。")

    # 决定使用哪个模型名称
    # 优先使用客户端请求中指定的模型（适用于聚合平台）
    # 如果客户端未指定，则使用后台设置的默认激活模型
    model_to_use = request.model
    provider = 'Unknown'
    if not model_to_use:
        active_model_name = model_manager.active_models['active_language_model']
        model_config = model_manager.get_model_config(active_model_name)
        if not model_config:
            raise HTTPException(status_code=503, detail=f"激活的模型 '{active_model_name}' 配置不存在。")
        model_to_use = model_config['name']
        provider = model_config.get('provider', 'Unknown')
    else:
        # 尝试获取模型配置
        model_config = model_manager.get_model_config(model_to_use)
        if model_config:
            provider = model_config.get('provider', 'Unknown')
        else:
            pricing = billing_service.get_model_pricing(model_to_use)
            provider = pricing.get('provider', 'Unknown')

    # 估算输入tokens
    input_tokens = estimate_input_tokens(request.messages)

    try:
        stream = client.chat.completions.create(
            model=model_to_use,
            messages=request.messages,
            stream=True
        )
        return StreamingResponse(
            stream_generator(stream, model_to_use, provider, input_tokens),
            media_type="text/event-stream"
        )
    except Exception as e:
        # 记录错误
        try:
            billing_service.log_request(
                model=model_to_use,
                provider=provider,
                request_type='chat',
                input_tokens=input_tokens,
                output_tokens=0,
                status='error',
                error_message=str(e)
            )
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"请求大模型服务时出错: {str(e)}")

from fastapi import APIRouter, UploadFile, File, HTTPException, Form
from app.core.model_manager import model_manager
from app.services.billing import billing_service
import base64
import time

router = APIRouter()


@router.post("/vision/completions", summary="视觉模型对话接口")
async def vision_completions(model: str | None = Form(None), image: UploadFile = File(...)):
    """接收上传的图片和文本描述，调用视觉模型进行分析，返回识别结果。支持客户端动态指定模型。"""
    client = model_manager.get_active_client('vision')
    if not client:
        raise HTTPException(status_code=503, detail="当前没有可用的视觉模型服务，请在后台管理界面配置。")

    # 决定使用哪个模型名称
    model_to_use = model
    provider = 'Unknown'
    if not model_to_use:
        active_model_name = model_manager.active_models['active_vision_model']
        model_config = model_manager.get_model_config(active_model_name)
        if not model_config:
            raise HTTPException(status_code=503, detail=f"激活的视觉模型 '{active_model_name}' 配置不存在。")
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

    # 读取图片内容并进行Base64编码
    contents = await image.read()
    base64_image = base64.b64encode(contents).decode('utf-8')
    image_url = f"data:{image.content_type};base64,{base64_image}"

    # 估算输入tokens (图片通常算作固定tokens + 文本)
    input_tokens = 85 + len("这张图片里最主要的物体是什么？请用中文回答，并用一句话描述它。") // 4

    start_time = time.time()
    status = 'success'
    error_message = None
    output_tokens = 0

    try:
        response = client.chat.completions.create(
            model=model_to_use,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "这张图片里最主要的物体是什么？请用中文回答，并用一句话描述它。"},
                        {
                            "type": "image_url",
                            "image_url": {"url": image_url},
                        },
                    ],
                }
            ],
            max_tokens=300,
        )

        ai_content = response.choices[0].message.content
        output_tokens = len(ai_content) // 4  # 粗略估算

        # 如果响应中包含usage信息，使用准确值
        if hasattr(response, 'usage') and response.usage:
            input_tokens = response.usage.prompt_tokens
            output_tokens = response.usage.completion_tokens

        duration_ms = int((time.time() - start_time) * 1000)

        # 此处仅为简化，实际应解析AI返回内容并构造成Flutter App需要的格式
        result = {
            "recognition_id": response.id,
            "objects": [
                {
                    "name": ai_content.split('\n')[0],
                    "description": ai_content
                }
            ]
        }

        # 记录使用情况
        try:
            billing_service.log_request(
                model=model_to_use,
                provider=provider,
                request_type='vision',
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                status=status,
                duration_ms=duration_ms
            )
        except Exception as log_error:
            print(f"记录使用日志失败: {log_error}")

        return result

    except Exception as e:
        status = 'error'
        error_message = str(e)
        duration_ms = int((time.time() - start_time) * 1000)

        # 记录错误
        try:
            billing_service.log_request(
                model=model_to_use,
                provider=provider,
                request_type='vision',
                input_tokens=input_tokens,
                output_tokens=0,
                status=status,
                duration_ms=duration_ms,
                error_message=error_message
            )
        except Exception:
            pass

        raise HTTPException(status_code=500, detail=f"请求视觉大模型服务时出错: {str(e)}")

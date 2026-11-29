from src.modules.intent_classifier.main import IntentClassifierSingleton
from src.modules.chat_bot.query_bot.schemas import (
    SQLGenerationRequest,
    AnswerGenerationRequest
)
from src.modules.chat_bot.schemas import Message
from src.modules.chat_bot.query_bot.service import QueryService
from src.modules.chat_bot.talk_bot.service import TalkService
from src.modules.chat_bot.rag_bot.service import RagService
import logging

logger = logging.getLogger(__name__)

class ChatService():
    intent_classifier = IntentClassifierSingleton.get()
 
    @staticmethod
    async def chat(data: Message):
        user_msg = data.message
    
        # 1. Phân loại Intent bằng Machine Learning (Nhanh & Chính xác)
        logger.info("Start to classify intent for '%s'", user_msg)
        role: int = ChatService.intent_classifier.predict(user_msg)
        logger.info("Detected role for '%s': %d", user_msg, role)
        # 2. Định tuyến (Routing)
        
        if role == 1:
            # Intent: Hỏi kiến thức (RAG)
            response = await RagService.rag(user_msg, data.chat_history)
            
            # Nếu là đoạn chat mới thì tạo title cho cuộc trò chuyện mới
            if not data.chat_history:
                title_of_new_conversation = await TalkService.make_title_for_new_conversation(
                    first_user_msg=user_msg,
                    first_bot_response=response
                )
                logger.info("Generated title for new conversation: %s", title_of_new_conversation)
                response["new_conversation_title"] = title_of_new_conversation
            
            return response
            
        elif role == 2:
            # Intent: Hỏi thông tin cá nhân/DB (Query)
            # Không cần kiểm tra đoạn chat mới vì đang ở bước 1 
            # là chuyển đổi tin nhắn thành mã SQL (generate_sql)
            # Việc tạo title cho đoạn chat mới sẽ được kiểm tra và tạo ở bước 2
            # là chuyển kết quả truy vấn thành câu trả lời thân thiện (generate_answer)
            return await QueryService.generate_sql(
                SQLGenerationRequest(
                    message = user_msg,
                    user_id = data.user_id,
                    role = data.role,
                    chat_history = data.chat_history
                )
            )
            
        else:
            # Intent: Chitchat/System Info (Talk)
            response = await TalkService.talk(user_msg, data.chat_history)
            
            # Nếu là đoạn chat mới thì tạo title cho cuộc trò chuyện mới
            if not data.chat_history:
                title_of_new_conversation = await TalkService.make_title_for_new_conversation(
                    first_user_msg=user_msg,
                    first_bot_response=response
                )
                logger.info("Generated title for new conversation: %s", title_of_new_conversation)
                response["new_conversation_title"] = title_of_new_conversation
            
            return response

    @staticmethod
    async def generate_sql(request: SQLGenerationRequest):
        return await QueryService.generate_sql(request)
 
    @staticmethod
    async def generate_answer(request: AnswerGenerationRequest):
        response = await QueryService.generate_answer(request)
        
        # Nếu là đoạn chat mới thì tạo title cho cuộc trò chuyện mới
        if not request.chat_history:
            title_of_new_conversation = await TalkService.make_title_for_new_conversation(
                first_user_msg=request.message,
                first_bot_response=response
            )
            logger.info("Generated title for new conversation: %s", title_of_new_conversation)
            response["new_conversation_title"] = title_of_new_conversation
        
        return response
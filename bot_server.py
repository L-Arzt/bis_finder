import os
import json
import time
import threading
from flask import Flask, request, jsonify
from flask_cors import CORS
import telebot

# Configuration
BOT_TOKEN = '8440875379:AAF-VHKEdDXqueJT5bVs-IQJyeWnhzJzt7I'
ADMIN_CHAT_ID = 6399179058
API_KEY_SECRET = os.getenv('API_KEY_SECRET', 'dev-secret')

# Initialize
bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)
CORS(app)

# File paths
APPROVED_FILE = 'approved_users.json'
PENDING_FILE = 'pending_users.json'
LOCK = threading.Lock()

# Simplified file operations
def load_data(filename, default=[]):
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default

def save_data(filename, data):
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

# Telegram bot handlers
@bot.message_handler(commands=['start'])
def handle_start(message):
    chat_id = message.chat.id
    username = message.from_user.username or f"{message.from_user.first_name or ''}"
    
    with LOCK:
        approved = load_data(APPROVED_FILE)
        pending = load_data(PENDING_FILE)
        
        if any(u['chat_id'] == chat_id for u in approved):
            bot.send_message(chat_id, "✅ Вы уже одобрены!")
            return
            
        if any(u['chat_id'] == chat_id for u in pending):
            bot.send_message(chat_id, "⏳ Заявка уже отправлена!")
            return
            
        pending.append({'chat_id': chat_id, 'username': username, 'ts': int(time.time())})
        save_data(PENDING_FILE, pending)
    
    bot.send_message(chat_id, "📨 Заявка отправлена администратору!")
    notify_admin(f"Новая заявка:\nID: {chat_id}\nUser: @{username}")

def notify_admin(text):
    try:
        bot.send_message(ADMIN_CHAT_ID, text)
    except Exception as e:
        print(f"Admin notify error: {e}")

# Admin commands
def is_admin(chat_id):
    return chat_id == ADMIN_CHAT_ID

@bot.message_handler(commands=['pending'])
def handle_pending(message):
    if not is_admin(message.chat.id):
        return
        
    pending = load_data(PENDING_FILE)
    if not pending:
        bot.send_message(ADMIN_CHAT_ID, "📭 Список заявок пуст")
        return
        
    text = "📋 Заявки:\n" + "\n".join([f"{p['chat_id']} - @{p.get('username','')}" for p in pending])
    bot.send_message(ADMIN_CHAT_ID, text)

@bot.message_handler(commands=['approve', 'reject'])
def handle_admin_action(message):
    if not is_admin(message.chat.id):
        return
        
    try:
        target_id = int(message.text.split()[1])
    except (IndexError, ValueError):
        bot.send_message(ADMIN_CHAT_ID, "❌ Используйте: /command <chat_id>")
        return
        
    command = message.text.split()[0][1:]
    
    with LOCK:
        pending = load_data(PENDING_FILE)
        approved = load_data(APPROVED_FILE)
        
        user = next((p for p in pending if p['chat_id'] == target_id), None)
        if not user:
            bot.send_message(ADMIN_CHAT_ID, "❌ Заявка не найдена")
            return
            
        if command == 'approve':
            pending = [p for p in pending if p['chat_id'] != target_id]
            approved.append(user)
            save_data(PENDING_FILE, pending)
            save_data(APPROVED_FILE, approved)
            bot.send_message(ADMIN_CHAT_ID, f"✅ Пользователь {target_id} одобрен")
            bot.send_message(target_id, "🎉 Ваша заявка одобрена!")
        else:
            pending = [p for p in pending if p['chat_id'] != target_id]
            save_data(PENDING_FILE, pending)
            bot.send_message(ADMIN_CHAT_ID, f"❌ Заявка {target_id} отклонена")

@bot.message_handler(commands=['list_approved'])
def handle_list_approved(message):
    if not is_admin(message.chat.id):
        return
        
    approved = load_data(APPROVED_FILE)
    if not approved:
        bot.send_message(ADMIN_CHAT_ID, "📭 Утверждённых пользователей нет")
        return
        
    text = "✅ Утверждённые:\n" + "\n".join([f"{a['chat_id']} - @{a.get('username','')}" for a in approved])
    bot.send_message(ADMIN_CHAT_ID, text)

# HTTP API

@app.route('/api/send_businesses', methods=['POST'])
def send_businesses():
    # API key check
    api_key = request.headers.get('X-API-Key') or request.args.get('api_key')
    if api_key != API_KEY_SECRET:
        return jsonify({'error': 'Unauthorized'}), 401

    # JSON validation
    if not request.is_json:
        return jsonify({'error': 'Content-Type must be application/json'}), 400
        
    data = request.get_json()
    if not data:
        return jsonify({'error': 'Empty JSON body'}), 400
        
    items = data.get('items', [])
    if not items:
        return jsonify({'error': 'No items provided'}), 400

    # Format messages
    def format_business(biz):
        parts = []
        fields = [
            ('', biz.get('name')),
            ('📍', biz.get('address')),
            ('📞', ', '.join(biz.get('phones', []))),
            ('🏷️', ', '.join(biz.get('categories', []))),
            ('🕒', biz.get('hours')),
            ('🌐', biz.get('url'))
        ]
        
        for emoji, value in fields:
            if value:
                parts.append(f"{emoji} {value}" if emoji else value)
        
        # Добавляем ссылку на Яндекс Карты, если есть ID организации
        yandex_id = biz.get('id') or biz.get('yandex_id') or biz.get('org_id')
        if yandex_id:
            yandex_url = f"https://yandex.ru/maps/org/{yandex_id}/"
            parts.append(f"🗺️ {yandex_url}")
        
        return "\n".join(parts)

    messages = []
    for item in items:
        message = format_business(item)
        if len(message) > 4096:
            message = message[:4090] + "..."
        messages.append(message)

    # Send to approved users
    approved = load_data(APPROVED_FILE)
    if not approved:
        return jsonify({'error': 'No approved users'}), 400

    sent_count = 0
    errors = []
    
    for user in approved:
        chat_id = user['chat_id']
        try:
            for message in messages:
                bot.send_message(chat_id, message)
                sent_count += 1
                time.sleep(0.1)
        except Exception as e:
            errors.append({'chat_id': chat_id, 'error': str(e)})

    return jsonify({
        'status': 'success',
        'sent_count': sent_count,
        'error_count': len(errors),
        'errors': errors
    })

# Health check endpoint
@app.route('/health', methods=['GET'])
def health_check():
    return jsonify({'status': 'ok', 'timestamp': time.time()})

# Run bot and Flask
def run_bot():
    print("🤖 Bot polling started...")
    bot.infinity_polling()

def run_flask():
    port = int(os.environ.get('PORT', 5001))
    print(f"🌐 Flask server starting on port {port}...")
    app.run(host='0.0.0.0', port=port, debug=False)

if __name__ == '__main__':
    # Create files if they don't exist
    load_data(APPROVED_FILE)
    load_data(PENDING_FILE)
    
    # Start bot in background thread
    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    
    # Start Flask (blocks)
    run_flask()
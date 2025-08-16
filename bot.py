import os
import logging
import gspread
import random
import string
import json
from datetime import datetime
from flask import Flask, request

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# --- Configuration ---
# Load from environment variables for deployment
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
SHEET_REGISTRATION = "Student Registration Manager"
SHEET_DOUBTS = "AspireSetGO doubt trackers"
# For the Google Credentials, we'll load the JSON content from an environment variable
GOOGLE_CREDS_JSON = os.getenv("GOOGLE_CREDS_JSON")
# In your local .env file, you might have GOOGLE_CREDS_JSON='{"type": "service_account", ...}'

# --- Logging ---
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

# --- Google Sheets and Drive Authentication ---
try:
    # Load credentials from the environment variable
    creds_dict = json.loads(GOOGLE_CREDS_JSON)
    gc = gspread.service_account_from_dict(creds_dict)
    sh_registration = gc.open(SHEET_REGISTRATION).sheet1
    sh_doubts = gc.open(SHEET_DOUBTS).sheet1
    logger.info("Successfully connected to Google Sheets.")
except Exception as e:
    logger.error(f"Failed to connect to Google Sheets: {e}")
    # Handle the error appropriately, maybe exit or alert
    
# --- States for Conversation Handler ---
PHONE, PASSWORD, DOUBT = range(3)
# You can add more states for registration if needed

# --- Flask App for Webhook from Google Apps Script ---
flask_app = Flask(__name__)

# This dictionary will map phone numbers to telegram chat_ids
# In a real-world app, you'd use a proper database (like Redis or PostgreSQL)
# For simplicity, we use a global dict. This will reset if the bot restarts.
phone_to_chat_id = {}


# --- Bot Functions ---

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Sends a welcome message and asks for login."""
    await update.message.reply_text(
        "Welcome to the AspireSetGo Doubt Portal!\n\n"
        "Please login to continue. Enter your registered phone number."
        # In a full version, you'd have Register/Login buttons here
    )
    return PHONE

async def phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Stores the phone number and asks for the password."""
    user_phone = update.message.text
    context.user_data['phone'] = user_phone
    
    # Check if user exists
    try:
        cell = sh_registration.find(user_phone, in_column=2) # Assuming phone is in column 2
        if not cell:
            await update.message.reply_text("This phone number is not registered. Please contact support or register.")
            return ConversationHandler.END
        
        # Store the mapping
        phone_to_chat_id[user_phone] = update.message.chat_id
        logger.info(f"Phone {user_phone} mapped to chat_id {update.message.chat_id}")
        
        await update.message.reply_text("Great! Now, please enter your password.")
        return PASSWORD

    except gspread.exceptions.CellNotFound:
        await update.message.reply_text("This phone number is not registered. Please contact support.")
        return ConversationHandler.END

async def password(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Checks the password and logs the user in."""
    user_password = update.message.text
    user_phone = context.user_data['phone']
    
    try:
        cell = sh_registration.find(user_phone, in_column=2)
        user_row = sh_registration.row_values(cell.row)
        # Assuming password is in column 6
        if user_row[5] == user_password:
            context.user_data['name'] = user_row[2] # Store name for later
            await update.message.reply_text(
                f"Login successful! Welcome, {context.user_data['name']}.\n\n"
                "You can now ask your doubt.\n\n"
                "➡️ Send a text message.\n"
                "➡️ Send an image.\n"
                "➡️ Send an image with a caption for more details.\n\n"
                "**If you want counselling, just write 'counselling' and your message.**"
            )
            return DOUBT
        else:
            await update.message.reply_text("Incorrect password. Please try logging in again with /start.")
            return ConversationHandler.END
    except Exception as e:
        logger.error(f"Error during password check: {e}")
        await update.message.reply_text("An error occurred. Please try again later.")
        return ConversationHandler.END

def generate_doubt_id(name: str) -> str:
    """Generates a doubt ID like RO123 from a name like Rohan."""
    prefix = name[:2].upper()
    suffix = ''.join(random.choices(string.ascii_uppercase + string.digits, k=3))
    return f"{prefix}{suffix}"

async def handle_doubt_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handles a text-based doubt."""
    user_phone = context.user_data['phone']
    user_name = context.user_data['name']
    doubt_text = update.message.text
    
    # Check for counselling keyword
    if 'counselling' in doubt_text.lower():
        await update.message.reply_text("Thank you for your counselling request. Our team will get back to you shortly.")
        # You can add logic here to send a notification to an admin
        return DOUBT

    doubt_id = generate_doubt_id(user_name)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Append to doubt tracker sheet
    row = [doubt_id, timestamp, user_phone, user_name, doubt_text, "", "Pending"]
    sh_doubts.append_row(row)
    
    await update.message.reply_text(f"Your doubt has been accepted!\nYour Doubt ID is: **{doubt_id}**")
    return DOUBT

async def handle_doubt_image(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handles an image-based doubt."""
    user_phone = context.user_data['phone']
    user_name = context.user_data['name']
    doubt_text = update.message.caption if update.message.caption else "See attached image"
    
    # For now, we just log it. Image upload to Drive is a more complex step
    # involving the Google Drive API. For simplicity, we'll skip the upload code here
    # but in a real scenario you would upload the file and get a link.
    image_link = "IMAGE_UPLOAD_TO_DRIVE_PENDING" # Placeholder

    doubt_id = generate_doubt_id(user_name)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Append to doubt tracker sheet
    row = [doubt_id, timestamp, user_phone, user_name, doubt_text, image_link, "Pending"]
    sh_doubts.append_row(row)

    await update.message.reply_text(f"Your doubt has been accepted!\nYour Doubt ID is: **{doubt_id}**")
    return DOUBT
    
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancels and ends the conversation."""
    await update.message.reply_text("Operation cancelled.")
    return ConversationHandler.END

# --- Flask Webhook for Google Script ---
@flask_app.route('/confirm_clearance', methods=['POST'])
def confirm_clearance():
    data = request.get_json()
    if not data or 'phone_number' not in data:
        return 'Invalid request', 400
    
    phone_number = data['phone_number']
    chat_id = phone_to_chat_id.get(str(phone_number)) # Ensure phone is string
    
    if chat_id:
        logger.info(f"Sending clearance confirmation to chat_id {chat_id}")
        # We need to run the async telegram function from this sync flask route
        # This is a bit advanced, but necessary
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        
        async def send_message():
            bot = Application.builder().token(TELEGRAM_TOKEN).build().bot
            keyboard = [
                [
                    InlineKeyboardButton("Yes, it's cleared!", callback_data=f"cleared_yes_{phone_number}"),
                    InlineKeyboardButton("No, I still have a doubt", callback_data=f"cleared_no_{phone_number}"),
                ]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await bot.send_message(chat_id=chat_id, text="A teacher marked your doubt as cleared. Is your doubt resolved?", reply_markup=reply_markup)

        loop.run_until_complete(send_message())
        return 'OK', 200
    else:
        logger.warning(f"Could not find chat_id for phone number {phone_number}")
        return 'Chat ID not found', 404

async def handle_cleared_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles the 'Yes' or 'No' from the clearance confirmation."""
    query = update.callback_query
    await query.answer()
    
    data = query.data.split('_')
    action = data[1]
    phone_number = data[2]
    
    if action == "yes":
        await query.edit_message_text(text="Great! Happy to help. Feel free to ask another doubt anytime.")
    
    elif action == "no":
        try:
            # Find the last doubt for this user and mark it as Pending again
            cell_list = sh_doubts.findall(phone_number, in_column=3)
            if cell_list:
                last_doubt_row = cell_list[-1].row
                sh_doubts.update_cell(last_doubt_row, 7, "Pending") # Column 7 is Status
                await query.edit_message_text(text="Understood. Your doubt has been marked as 'Pending' again. A teacher will get back to you.")
            else:
                await query.edit_message_text(text="Could not find your original doubt. Please contact support.")

        except Exception as e:
            logger.error(f"Error updating sheet for 'No' callback: {e}")
            await query.edit_message_text(text="An error occurred while updating the status. Please inform a teacher manually.")


# --- Main Application Setup ---
def main() -> None:
    """Run the bot."""
    application = Application.builder().token(TELEGRAM_TOKEN).build()

    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, phone)],
            PASSWORD: [MessageHandler(filters.TEXT & ~filters.COMMAND, password)],
            DOUBT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_doubt_text),
                MessageHandler(filters.PHOTO, handle_doubt_image),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    application.add_handler(conv_handler)
    application.add_handler(CallbackQueryHandler(handle_cleared_callback, pattern='^cleared_'))
    
    # Run the Flask app in a separate thread
    import threading
    threading.Thread(target=lambda: flask_app.run(host='0.0.0.0', port=8080)).start()
    
    # Start polling for development. For deployment, you'd use a webhook.
    logger.info("Starting bot polling...")
    application.run_polling()

if __name__ == "__main__":
    main()
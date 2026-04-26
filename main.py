import os
import time
import shutil
from pathlib import Path
from typing import List
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
import logging

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Converters
from pdf2docx import Converter
from PIL import Image
from pypdf import PdfWriter, PdfReader
import pandas as pd

# App setup
app = FastAPI(title="MicroSaaS Conversor API")

# Allow all CORS for the Netlify frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Temp directory setup
TEMP_DIR = Path("../temp_files")
TEMP_DIR.mkdir(parents=True, exist_ok=True)

# IP Rate Limiting (In-memory mock for MVP)
# In production, use Redis or a Database
IP_CREDITS = {}
FREE_CREDITS = 3

def get_client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"

def check_credits(ip: str):
    if ip not in IP_CREDITS:
        IP_CREDITS[ip] = FREE_CREDITS
    
    if IP_CREDITS[ip] <= 0:
        raise HTTPException(
            status_code=402, 
            detail="Limite de créditos excedido. Adquira mais créditos para continuar."
        )
    return True

def consume_credit(ip: str):
    if ip in IP_CREDITS and IP_CREDITS[ip] > 0:
        IP_CREDITS[ip] -= 1

@app.get("/api/credits")
async def get_credits(request: Request):
    ip = get_client_ip(request)
    if ip not in IP_CREDITS:
        IP_CREDITS[ip] = FREE_CREDITS
    return {"ip": ip, "credits": IP_CREDITS[ip]}

# Background Task for Cleanup
def cleanup_temp_dir():
    current_time = time.time()
    logger.info("Running cleanup task...")
    for filename in os.listdir(TEMP_DIR):
        file_path = os.path.join(TEMP_DIR, filename)
        try:
            if os.path.isfile(file_path):
                # Delete files older than 1 hour
                if os.stat(file_path).st_mtime < current_time - 3600:
                    os.remove(file_path)
                    logger.info(f"Deleted old file: {file_path}")
        except Exception as e:
            logger.error(f"Error deleting file {file_path}: {e}")

# Routes

@app.post("/api/convert/pdf-to-word")
async def convert_pdf_to_word(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    ip = get_client_ip(request)
    check_credits(ip)

    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="O arquivo deve ser um PDF.")

    timestamp = int(time.time())
    input_path = TEMP_DIR / f"{timestamp}_{file.filename}"
    output_filename = f"{timestamp}_{file.filename.rsplit('.', 1)[0]}.docx"
    output_path = TEMP_DIR / output_filename

    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        cv = Converter(str(input_path))
        cv.convert(str(output_path), start=0, end=None)
        cv.close()
        
        consume_credit(ip)
        background_tasks.add_task(cleanup_temp_dir)
        
        return FileResponse(
            path=output_path, 
            filename=file.filename.replace(".pdf", ".docx"), 
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
    except Exception as e:
        logger.error(f"Error converting PDF to Word: {e}")
        raise HTTPException(status_code=500, detail=f"Erro na conversão: {str(e)}")

@app.post("/api/compress/image")
async def compress_image(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...), quality: int = Form(60)):
    ip = get_client_ip(request)
    check_credits(ip)

    timestamp = int(time.time())
    input_path = TEMP_DIR / f"{timestamp}_{file.filename}"
    output_filename = f"{timestamp}_compressed_{file.filename}"
    output_path = TEMP_DIR / output_filename

    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        with Image.open(input_path) as img:
            # Convert to RGB if saving as JPEG and image has alpha channel
            if img.format in ['PNG', 'WEBP'] and img.mode in ('RGBA', 'LA') and file.filename.lower().endswith(('.jpg', '.jpeg')):
                background = Image.new('RGB', img.size, (255, 255, 255))
                background.paste(img, mask=img.split()[3]) # 3 is the alpha channel
                img = background
            
            img.save(output_path, optimize=True, quality=quality)
            
        consume_credit(ip)
        background_tasks.add_task(cleanup_temp_dir)
        
        return FileResponse(path=output_path, filename=f"compressed_{file.filename}")
    except Exception as e:
        logger.error(f"Error compressing image: {e}")
        raise HTTPException(status_code=500, detail=f"Erro na compressão: {str(e)}")

@app.post("/api/convert/image")
async def convert_image(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...), target_format: str = Form("webp")):
    ip = get_client_ip(request)
    check_credits(ip)

    timestamp = int(time.time())
    input_path = TEMP_DIR / f"{timestamp}_{file.filename}"
    original_name = file.filename.rsplit('.', 1)[0]
    output_filename = f"{timestamp}_{original_name}.{target_format.lower()}"
    output_path = TEMP_DIR / output_filename

    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        with Image.open(input_path) as img:
            if target_format.lower() in ['jpg', 'jpeg'] and img.mode in ('RGBA', 'LA'):
                background = Image.new('RGB', img.size, (255, 255, 255))
                background.paste(img, mask=img.split()[3])
                img = background
            
            img.save(output_path, format=target_format.upper())
            
        consume_credit(ip)
        background_tasks.add_task(cleanup_temp_dir)
        
        return FileResponse(path=output_path, filename=f"{original_name}.{target_format.lower()}")
    except Exception as e:
        logger.error(f"Error converting image: {e}")
        raise HTTPException(status_code=500, detail=f"Erro na conversão: {str(e)}")

@app.post("/api/merge/pdf")
async def merge_pdf(request: Request, background_tasks: BackgroundTasks, files: List[UploadFile] = File(...)):
    ip = get_client_ip(request)
    check_credits(ip)

    if len(files) < 2:
        raise HTTPException(status_code=400, detail="Envie pelo menos 2 arquivos PDF para mesclar.")

    timestamp = int(time.time())
    merger = PdfWriter()
    
    temp_paths = []
    
    try:
        for file in files:
            if not file.filename.lower().endswith('.pdf'):
                raise HTTPException(status_code=400, detail=f"Arquivo inválido: {file.filename}")
                
            path = TEMP_DIR / f"{timestamp}_{file.filename}"
            temp_paths.append(path)
            with open(path, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)
            
            merger.append(str(path))

        output_filename = f"{timestamp}_merged.pdf"
        output_path = TEMP_DIR / output_filename
        
        merger.write(str(output_path))
        merger.close()
        
        consume_credit(ip)
        background_tasks.add_task(cleanup_temp_dir)
        
        return FileResponse(path=output_path, filename="merged_document.pdf", media_type="application/pdf")
    except Exception as e:
        logger.error(f"Error merging PDFs: {e}")
        raise HTTPException(status_code=500, detail=f"Erro no merge: {str(e)}")

@app.post("/api/convert/excel")
async def convert_excel(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    ip = get_client_ip(request)
    check_credits(ip)

    filename_lower = file.filename.lower()
    if not (filename_lower.endswith('.csv') or filename_lower.endswith('.xlsx')):
        raise HTTPException(status_code=400, detail="Apenas CSV ou XLSX são suportados.")

    timestamp = int(time.time())
    input_path = TEMP_DIR / f"{timestamp}_{file.filename}"
    original_name = file.filename.rsplit('.', 1)[0]
    
    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        if filename_lower.endswith('.csv'):
            output_filename = f"{timestamp}_{original_name}.xlsx"
            output_path = TEMP_DIR / output_filename
            df = pd.read_csv(input_path)
            df.to_excel(output_path, index=False)
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            download_name = f"{original_name}.xlsx"
        else: # .xlsx
            output_filename = f"{timestamp}_{original_name}.csv"
            output_path = TEMP_DIR / output_filename
            df = pd.read_excel(input_path)
            df.to_csv(output_path, index=False)
            media_type = "text/csv"
            download_name = f"{original_name}.csv"
            
        consume_credit(ip)
        background_tasks.add_task(cleanup_temp_dir)
        
        return FileResponse(path=output_path, filename=download_name, media_type=media_type)
    except Exception as e:
        logger.error(f"Error converting spreadsheet: {e}")
        raise HTTPException(status_code=500, detail=f"Erro na conversão: {str(e)}")

# Mock Webhook for payments (Stripe/MercadoPago)
class WebhookData(BaseModel):
    ip: str
    amount_paid: float
    status: str

@app.post("/api/webhook/payment")
async def payment_webhook(data: WebhookData):
    if data.status == "approved":
        if data.ip in IP_CREDITS:
            IP_CREDITS[data.ip] += 50 # Add 50 credits
        else:
            IP_CREDITS[data.ip] = 50
        return {"status": "success", "message": "Créditos adicionados", "new_balance": IP_CREDITS[data.ip]}
    return {"status": "ignored"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)

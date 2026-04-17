import os
import shutil
import io
import base64
import zipfile
import threading
import time

import fitz  # PyMuPDF
from PIL import Image, ImageStat
from typing import List, Optional

from fastapi import FastAPI, UploadFile, File, BackgroundTasks, Form
from fastapi.responses import FileResponse
from pdf2docx import Converter
from werkzeug.utils import secure_filename
from fastapi.middleware.cors import CORSMiddleware

# ==============================================================================
# CONFIGURAÇÃO INICIAL
# ==============================================================================

app = FastAPI(title="Conversor OAB-PE")

app.add_middleware(
    CORSMiddleware, 
    allow_origins=["*"], 
    allow_methods=["*"], 
    allow_headers=["*"]
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STORAGE = os.path.join(BASE_DIR, "arquivos_intranet")
os.makedirs(STORAGE, exist_ok=True)


# ==============================================================================
# LIMPEZA DE ARQUIVOS
# ==============================================================================

def faxina_automatica():
    while True:
        try:
            agora = time.time()
            limite = agora - (30 * 60)
            for nome in os.listdir(STORAGE):
                caminho = os.path.join(STORAGE, nome)
                if os.path.isfile(caminho) and os.path.getmtime(caminho) < limite:
                    os.remove(caminho)
        except: pass
        time.sleep(900)

threading.Thread(target=faxina_automatica, daemon=True).start()


def limpar_pos_download(path: str):
    try:
        time.sleep(5)
        if os.path.exists(path): os.remove(path)
    except: pass


# ==============================================================================
# ROTA DE DOWNLOAD
# ==============================================================================

@app.get("/baixar/{n}")
async def baixar(n: str, bt: BackgroundTasks):
    nome_limpo = secure_filename(n)
    path = os.path.join(STORAGE, nome_limpo)
    
    if os.path.exists(path):
        bt.add_task(limpar_pos_download, path)
        return FileResponse(path=path, filename=nome_limpo, media_type='application/pdf')
    
    return {"erro": "Arquivo não encontrado"}


# ==============================================================================
# MOTOR DE IMAGEM (CORREÇÃO DE FUNDO PRETO E QR CODE)
# ==============================================================================

def tratar_imagem_blindado(img_pil):
    """ 
    Garante fundo branco em logos e assinaturas transparentes.
    Evita que o QR code da página 5 vire um bloco preto.
    """
    if img_pil.mode in ("RGBA", "LA", "P"):
        img_pil = img_pil.convert("RGBA")
        
        # Cria fundo branco puro
        fundo_br = Image.new("RGBA", img_pil.size, (255, 255, 255, 255))
        
        # Cola a imagem original respeitando a transparência
        fundo_br.paste(img_pil, (0, 0), img_pil)
        
        return fundo_br.convert("RGB")
    
    return img_pil.convert("RGB")


# ==============================================================================
# COMPRESSÃO DE IMAGENS PARA PDF (COR E P&B)
# ==============================================================================

@app.post("/comprimir_cor")
async def comprimir_cor(arquivo: UploadFile = File(...)):
    n_s = secure_filename(arquivo.filename)
    nome_base = os.path.splitext(n_s)[0]
    
    # NOME CORRIGIDO: Nome original + _comprimido
    nome_saida = f"{nome_base}_comprimido.pdf"
    
    p_in = os.path.join(STORAGE, f"in_{int(time.time())}_{n_s}")
    p_out = os.path.join(STORAGE, nome_saida)
    
    with open(p_in, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    doc = fitz.open(p_in)
    
    for pag in doc:
        for img in pag.get_images(full=True):
            xref = img[0]
            base = doc.extract_image(xref)
            img_orig_bytes = base["image"]
            
            # Carrega e trata a imagem
            pil = tratar_imagem_blindado(Image.open(io.BytesIO(img_orig_bytes)))
            
            # REDUÇÃO AGRESSIVA: Limite de 900px para arquivos de 15MB
            if pil.width > 900 or pil.height > 900:
                pil.thumbnail((900, 900), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            # QUALIDADE 20: Essencial para atingir os 2MB sem perder a leitura
            pil.save(buf, format="JPEG", quality=20, optimize=True)
            new_bytes = buf.getvalue()
            
            # SÓ SUBSTITUI SE REALMENTE DIMINUIR O TAMANHO
            if len(new_bytes) < len(img_orig_bytes):
                pag.replace_image(xref, stream=new_bytes)
            
    doc.save(p_out, garbage=4, deflate=True)
    doc.close()
    os.remove(p_in)
    
    return {"nome_para_baixar": nome_saida}


@app.post("/comprimir_pb")
async def comprimir_pb(arquivo: UploadFile = File(...)):
    n_s = secure_filename(arquivo.filename)
    nome_base = os.path.splitext(n_s)[0]
    nome_saida = f"{nome_base}_pb.pdf"
    
    p_in = os.path.join(STORAGE, f"in_pb_{int(time.time())}_{n_s}")
    p_out = os.path.join(STORAGE, nome_saida)
    
    with open(p_in, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    doc = fitz.open(p_in)
    for pag in doc:
        for img in pag.get_images(full=True):
            xref = img[0]
            base = doc.extract_image(xref)
            img_orig_bytes = base["image"]
            
            pil = tratar_imagem_blindado(Image.open(io.BytesIO(img_orig_bytes))).convert("L")
            
            # Redução agressiva para P&B
            if pil.width > 800:
                pil.thumbnail((800, 800), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            pil.save(buf, format="JPEG", quality=15, optimize=True)
            new_bytes = buf.getvalue()
            
            if len(new_bytes) < len(img_orig_bytes):
                pag.replace_image(xref, stream=new_bytes)
            
    doc.save(p_out, garbage=4, deflate=True)
    doc.close()
    os.remove(p_in)
    
    return {"nome_para_baixar": nome_saida}


# ==============================================================================
# FERRAMENTAS DE GIRO E MESA DE LUZ
# ==============================================================================

@app.post("/renderizar_paginas")
async def renderizar(arquivo: UploadFile = File(...)):
    n_temp = f"giro_{int(time.time())}_{secure_filename(arquivo.filename)}"
    path = os.path.join(STORAGE, n_temp)
    with open(path, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    doc = fitz.open(path)
    data = []
    for i in range(len(doc)):
        pix = doc[i].get_pixmap(matrix=fitz.Matrix(0.3, 0.3))
        data.append({
            "Numero": i+1, 
            "PreviewBase64": base64.b64encode(pix.tobytes("png")).decode("utf-8"), 
            "Rotacao": 0, 
            "ArquivoOriginal": n_temp
        })
    doc.close()
    return data


@app.post("/executar_giro")
async def executar_giro(paginas: List[dict]):
    if not paginas: return {"erro": "Vazio"}
    n_temp = paginas[0].get("ArquivoOriginal") or paginas[0].get("arquivoOriginal")
    c_in = os.path.join(STORAGE, n_temp)
    
    nome_orig = n_temp.split('_', 2)[-1]
    nome_base = os.path.splitext(nome_orig)[0]
    nome_out = f"{nome_base}_girado.pdf"
    
    c_out = os.path.join(STORAGE, nome_out)
    doc = fitz.open(c_in)
    for p in paginas:
        idx = (p.get("Numero") or p.get("numero")) - 1
        rot = p.get("Rotacao") or p.get("rotacao") or 0
        if rot != 0: doc[idx].set_rotation(rot)
            
    doc.save(c_out, garbage=4, deflate=True)
    doc.close()
    if os.path.exists(c_in): os.remove(c_in)
    return {"nome_para_baixar": nome_out}


# ==============================================================================
# UNIÃO, EXTRAÇÃO E DIVISÃO
# ==============================================================================

@app.post("/unir_pdfs")
async def unir(arquivos: List[UploadFile] = File(...)):
    nome_out = f"Unido_OAB_{int(time.time())}.pdf"
    c_out = os.path.join(STORAGE, nome_out)
    d_f = fitz.open()
    for arq in arquivos:
        c_t = os.path.join(STORAGE, f"u_{int(time.time())}_{secure_filename(arq.filename)}")
        with open(c_t, "wb") as f: shutil.copyfileobj(arq.file, f)
        t = fitz.open(c_t); d_f.insert_pdf(t); t.close(); os.remove(c_t)
    d_f.save(c_out, garbage=4, deflate=True); d_f.close()
    return {"nome_para_baixar": nome_out}


@app.post("/extrair_paginas")
async def extrair_paginas(
    arquivo: UploadFile = File(...), 
    paginas: str = Form(...) # O Blazor deve enviar como 'paginas'
):
    n_s = secure_filename(arquivo.filename)
    p_in = os.path.join(STORAGE, f"ex_{int(time.time())}_{n_s}")
    nome_saida = f"Extraido_{n_s}"
    p_out = os.path.join(STORAGE, nome_saida)
    
    with open(p_in, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    doc = fitz.open(p_in)
    # Lógica de extração baseada na string (ex: "1,3,5-10")
    # ... (sua lógica de extração aqui)
    doc.save(p_out)
    doc.close()
    os.remove(p_in)
    return {"nome_para_baixar": nome_saida}

# ==============================================================================
# MÓDULOS DE DIVISÃO
# ==============================================================================

@app.post("/dividir_pdf")
async def dividir(arquivo: UploadFile = File(...), paginas_por_arquivo: int = Form(...)):
    n_s = secure_filename(arquivo.filename); base = os.path.splitext(n_s)[0]; p_in = os.path.join(STORAGE, f"dp_{n_s}")
    with open(p_in, "wb") as f: shutil.copyfileobj(arquivo.file, f)
    doc = fitz.open(p_in); gerados = []
    for i in range(0, len(doc), paginas_por_arquivo):
        d_n = fitz.open(); fim = min(i + paginas_por_arquivo - 1, len(doc) - 1); d_n.insert_pdf(doc, from_page=i, to_page=fim)
        n_p = f"{base}_Parte_{(i//paginas_por_arquivo)+1}.pdf"; d_n.save(os.path.join(STORAGE, n_p), garbage=4, deflate=True); d_n.close(); gerados.append(n_p)
    doc.close(); os.remove(p_in); return {"arquivos_multiplos": gerados}


@app.post("/converter")
async def converter_word(arquivos: List[UploadFile] = File(...)):
    gerados = []
    for arq in arquivos:
        n_s = secure_filename(arq.filename)
        base = os.path.splitext(n_s)[0]
        nome_docx = f"{base}.docx"
        p_in = os.path.join(STORAGE, f"cw_{int(time.time())}_{n_s}")
        p_out = os.path.join(STORAGE, nome_docx)
        
        with open(p_in, "wb") as f:
            shutil.copyfileobj(arq.file, f)
            
        cv = Converter(p_in)
        cv.convert(p_out)
        cv.close()
        os.remove(p_in)
        gerados.append(nome_docx)
        
    return {"arquivos_multiplos": gerados}

@app.post("/dividir_pdf_tamanho")
async def dividir_pdf_tamanho(arquivo: UploadFile = File(...), tamanho_mb: float = Form(...)):
    """ Divide o PDF garantindo que cada parte tenha no máximo X MB """
    n_s = secure_filename(arquivo.filename)
    base = os.path.splitext(n_s)[0]
    p_in = os.path.join(STORAGE, f"dm_{int(time.time())}_{n_s}")
    
    with open(p_in, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    doc_orig = fitz.open(p_in)
    total = len(doc_orig)
    bytes_max = tamanho_mb * 1024 * 1024
    
    gerados = []
    ini = 0
    parte = 1
    
    while ini < total:
        fim = ini
        while fim < total:
            # Testa o tamanho do bloco selecionado
            test = fitz.open(p_in)
            test.select(list(range(ini, fim + 1)))
            
            # Escreve em memória para checar peso
            buffer = test.write(garbage=4, deflate=True)
            tamanho_atual = len(buffer)
            test.close()
            
            if tamanho_atual > bytes_max:
                if fim == ini:
                    fim += 1
                break
            
            fim += 1
        d_n = fitz.open(p_in)
        d_n.select(list(range(ini, fim)))
        
        nome_p = f"{base}_Parte_{parte}.pdf"
        caminho_p = os.path.join(STORAGE, nome_p)
        
        d_n.save(caminho_p, garbage=4, deflate=True)
        d_n.close()
        
        gerados.append(nome_p)
        ini = fim
        parte += 1
        
    doc_orig.close()
    if os.path.exists(p_in):
        os.remove(p_in)
        return {"arquivos_multiplos": gerados}

@app.post("/img_para_pdf")
async def img(arquivos: List[UploadFile] = File(...)):
    n_out = f"Imagens_{int(time.time())}.pdf"; p_out = os.path.join(STORAGE, n_out); doc = fitz.open()
    for arq in arquivos:
        img_pdf = fitz.open("img", arq.file.read()).convert_to_pdf(); doc.insert_pdf(fitz.open("pdf", img_pdf))
    doc.save(p_out); doc.close(); return {"nome_para_baixar": n_out}


@app.post("/zipar_arquivos")
async def zipar(dados: dict):
    nomes = dados.get("arquivos", []); n_zip = f"OAB_Pacote_{int(time.time())}.zip"; p_zip = os.path.join(STORAGE, n_zip)
    with zipfile.ZipFile(p_zip, 'w') as zf:
        for n in nomes:
            p = os.path.join(STORAGE, n)
            if os.path.exists(p): zf.write(p, arcname=n)
    return {"nome_zip": n_zip}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
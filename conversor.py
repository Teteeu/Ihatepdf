import os, shutil, io
import fitz  # PyMuPDF
import zipfile
import threading
import time
from PIL import Image
from typing import List, Optional
from fastapi import FastAPI, UploadFile, File, BackgroundTasks, Form
from fastapi.responses import FileResponse
from pdf2docx import Converter
from werkzeug.utils import secure_filename
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Conversor OAB-PE")

# Libera o acesso para o Blazor
app.add_middleware(
    CORSMiddleware, 
    allow_origins=["*"], 
    allow_methods=["*"], 
    allow_headers=["*"]
)

# Configuração de caminhos
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STORAGE = os.path.join(BASE_DIR, "arquivos_intranet")
os.makedirs(STORAGE, exist_ok=True)
def faxina_automatica():
    print(f"👻 Faxineiro Fantasma: Iniciado e vigiando a pasta {STORAGE}")
    while True:
        try:
            agora = time.time()
            limite_tempo = agora - (60 * 60) # 1 hora
            for nome_arquivo in os.listdir(STORAGE):
                caminho_completo = os.path.join(STORAGE, nome_arquivo)
                if os.path.isfile(caminho_completo):
                    if os.path.getmtime(caminho_completo) < limite_tempo:
                        os.remove(caminho_completo)
                        print(f"🧹 Faxina: {nome_arquivo} removido (tempo expirado).")
        except Exception as e:
            print(f"Erro no faxineiro: {e}")
        time.sleep(1800) # Dorme por 30 minutos

# Inicia a thread em segundo plano
threading.Thread(target=faxina_automatica, daemon=True).start()
def processar(pdf_path, docx_path):
    try:
        cv = Converter(pdf_path)
        # Tenta identificar o logo como cabeçalho para não sobrepor o texto
        cv.convert(docx_path, start=0, end=None, convert_header_footer=True)
        cv.close()
        if os.path.exists(pdf_path): os.remove(pdf_path)
    except Exception as e:
        print(f"Erro na conversão: {e}")

@app.post("/converter")
async def converter(
    arquivos: Optional[List[UploadFile]] = File(None),
    arquivo: Optional[UploadFile] = File(None)
):
    lista_final = arquivos or []
    if arquivo:
        lista_final.append(arquivo)
        
    # Trava de segurança caso venha vazio
    if not lista_final:
        return {"erro": "Nenhum arquivo foi recebido pelo servidor."}

    arquivos_gerados = []
    
    for arq in lista_final:
        nome_limpo = secure_filename(arq.filename)
        nome_base = os.path.splitext(nome_limpo)[0]
        
        # Cria um temporário seguro para não dar conflito se enviarem nomes iguais
        p_path = os.path.join(STORAGE, f"temp_cv_{int(time.time())}_{nome_limpo}")
        d_path = os.path.join(STORAGE, f"{nome_base}.docx")

        with open(p_path, "wb") as f:
            shutil.copyfileobj(arq.file, f)
            
        processar(p_path, d_path)
        
        if os.path.exists(d_path):
            arquivos_gerados.append(f"{nome_base}.docx")
            
    if len(arquivos_gerados) == 1:
        return {"nome_para_baixar": arquivos_gerados[0]}
    elif len(arquivos_gerados) > 1:
        return {"arquivos_multiplos": arquivos_gerados}
    else:
        return {"erro": "Falha na conversão dos arquivos."}

def remover_arquivo_apos_download(path: str):
    try:
        if os.path.exists(path):
            os.remove(path)
            print(f"Lixeira limpa: {path} deletado do servidor.")
    except Exception as e:
        print(f"Erro ao tentar deletar o arquivo {path}: {e}")

@app.get("/baixar/{n}")
async def baixar(n: str, bt: BackgroundTasks):
    path = os.path.join(STORAGE, secure_filename(n))
    
    if os.path.exists(path):
        bt.add_task(remover_arquivo_apos_download, path)
        
        return FileResponse(path=path, filename=n)
    
    return {"erro": "Arquivo não encontrado"}

import io
from PIL import Image

# 1. FUNÇÃO DE PROCESSAMENTO (COM RETORNO DE SUCESSO/FALHA)
def processar_compressao_cor(pdf_path, output_path):
    try:
        doc = fitz.open(pdf_path)
        qualidade = 40
        largura_max = 1500

        for pagina in doc:
            # Lista de imagens da página
            img_list = pagina.get_images(full=True)
            for img in img_list:
                xref = img[0]
                try:
                    base_image = doc.extract_image(xref)
                    image_bytes = base_image["image"]
                    image_pil = Image.open(io.BytesIO(image_bytes))

                    # Redimensiona se for muito grande
                    if image_pil.width > largura_max or image_pil.height > largura_max:
                        ratio = largura_max / float(max(image_pil.width, image_pil.height))
                        new_size = (int(image_pil.width * ratio), int(image_pil.height * ratio))
                        image_pil = image_pil.resize(new_size, Image.Resampling.LANCZOS)

                    # Converte para RGB (remove transparência que o JPEG não aceita)
                    if image_pil.mode in ("RGBA", "P"):
                        image_pil = image_pil.convert("RGB")

                    buffer = io.BytesIO()
                    image_pil.save(buffer, format="JPEG", quality=qualidade, optimize=True)
                    
                    # Substitui a imagem no PDF original
                    pagina.replace_image(xref, stream=buffer.getvalue())
                except Exception as e_img:
                    print(f"Pulando imagem com erro: {e_img}")
                    continue

        # Salva com compressão de objetos
        doc.save(output_path, garbage=4, deflate=True, clean=True)
        doc.close()
        
        # Limpeza do temporário
        if os.path.exists(pdf_path): os.remove(pdf_path)
        return True
    except Exception as e:
        print(f"Erro crítico na compressão: {e}")
        return False

# 2. ROTA ATUALIZADA (MAIS DEFENSIVA)
@app.post("/comprimir_cor")
async def comprimir_cor(arquivo: UploadFile = File(...)):
    nome_limpo = secure_filename(arquivo.filename)
    nome_base = os.path.splitext(nome_limpo)[0]
    nome_final = f"{nome_base}_comprimido.pdf"
    
    p_path = os.path.join(STORAGE, f"temp_cor_{nome_limpo}")
    c_path = os.path.join(STORAGE, nome_final)

    # Salva o arquivo que veio do Blazor
    with open(p_path, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)

    # Tenta processar e verifica o retorno
    sucesso = processar_compressao_cor(p_path, c_path)

    if sucesso and os.path.exists(c_path):
        return {"nome_para_baixar": nome_final}
    else:
        # Se chegou aqui, algo deu errado no motor de compressão
        return {"erro": "O motor de compressão falhou em gerar o arquivo."}

#COMPRESSOR P&B#

def processar_compressao_pb(pdf_path, output_path):
    try:
        doc = fitz.open(pdf_path)
        qualidade = 30  # Qualidade menor para P&B ser mais leve
        largura_max = 1200 # Limite um pouco menor para economizar mais espaço

        for pagina in doc:
            img_list = pagina.get_images(full=True)
            for img in img_list:
                xref = img[0]
                try:
                    base_image = doc.extract_image(xref)
                    image_bytes = base_image["image"]
                    image_pil = Image.open(io.BytesIO(image_bytes))

                    # 1. Redimensiona se for muito grande
                    if image_pil.width > largura_max or image_pil.height > largura_max:
                        ratio = largura_max / float(max(image_pil.width, image_pil.height))
                        new_size = (int(image_pil.width * ratio), int(image_pil.height * ratio))
                        image_pil = image_pil.resize(new_size, Image.Resampling.LANCZOS)

                    # 2. 🔥 A MÁGICA DO P&B: Converte para tons de cinza (L = Luminance)
                    image_pil = image_pil.convert("L")

                    buffer = io.BytesIO()
                    # Salvamos como JPEG mesmo sendo P&B para garantir alta compressão
                    image_pil.save(buffer, format="JPEG", quality=qualidade, optimize=True)
                    
                    # 3. Substitui a imagem no PDF
                    pagina.replace_image(xref, stream=buffer.getvalue())
                except Exception as e_img:
                    print(f"Ignorando imagem incompatível no P&B: {e_img}")
                    continue

        # Salva com compressão máxima de objetos
        doc.save(output_path, garbage=4, deflate=True, clean=True)
        doc.close()
        
        if os.path.exists(pdf_path): os.remove(pdf_path)
        return True
    except Exception as e:
        print(f"Erro crítico no motor P&B: {e}")
        return False
@app.post("/comprimir_pb")
async def comprimir_pb(arquivo: UploadFile = File(...)):
    nome_limpo = secure_filename(arquivo.filename)
    nome_base = os.path.splitext(nome_limpo)[0]
    nome_final = f"{nome_base}_PB_ULTRA.pdf"
    
    p_path = os.path.join(STORAGE, f"temp_pb_{nome_limpo}")
    c_path = os.path.join(STORAGE, nome_final)

    with open(p_path, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)

    # Executa o processamento e checa o retorno
    sucesso = processar_compressao_pb(p_path, c_path)

    if sucesso and os.path.exists(c_path):
        return {"nome_para_baixar": nome_final}
    else:
        return {"erro": "O motor P&B falhou em processar este arquivo específico."}
    

    # UNIR VÁRIOS PDFs

def processar_uniao(lista_caminhos, caminho_saida):
    try:
        doc_final = fitz.open()
        for caminho in lista_caminhos:
            if os.path.exists(caminho):
                doc_temp = fitz.open(caminho)
                doc_final.insert_pdf(doc_temp)
                doc_temp.close()
        
        # Salva o arquivo final unido e otimizado
        doc_final.save(caminho_saida, garbage=4, deflate=True)
        doc_final.close()
        return True
    except Exception as e:
        print(f"Erro ao unir arquivos: {e}")
        return False

@app.post("/unir_pdfs")
async def unir_pdfs(arquivos: List[UploadFile] = File(...)):
    # Gera um nome único para o arquivo unido
    nome_final = f"Documento_Unificado_OAB_{int(time.time())}.pdf"
    caminho_saida = os.path.join(STORAGE, nome_final)
    
    caminhos_temporarios = []
    
    try:
        # Salva todos os arquivos enviados pelo Blazor em pastas temporárias
        for arq in arquivos:
            nome_temp = secure_filename(arq.filename)
            caminho_temp = os.path.join(STORAGE, f"temp_unir_{int(time.time())}_{nome_temp}")
            
            with open(caminho_temp, "wb") as f:
                shutil.copyfileobj(arq.file, f)
            
            caminhos_temporarios.append(caminho_temp)
        
        # Chama a função para juntar tudo em um só
        sucesso = processar_uniao(caminhos_temporarios, caminho_saida)
        
        if sucesso and os.path.exists(caminho_saida):
            return {"nome_para_baixar": nome_final}
        else:
            return {"erro": "Falha ao unir os documentos."}
            
    except Exception as e:
        print(f"Erro na rota de união: {e}")
        return {"erro": str(e)}
    finally:
        # Limpa os arquivos temporários individuais após a união
        for temp in caminhos_temporarios:
            if os.path.exists(temp):
                os.remove(temp)

    # ---  EXTRATOR DE PÁGINAS  ---

def processar_extracao(caminho_entrada, caminho_saida, string_paginas):
    doc_original = fitz.open(caminho_entrada)
    total_paginas = len(doc_original)
    
    paginas_alvo = set()
    # Pega o texto "1, 3, 5-7" e quebra em partes lógicas
    partes = string_paginas.replace(" ", "").split(",")
    
    for parte in partes:
        if "-" in parte:
            try:
                inicio, fim = parte.split("-")
                for p in range(int(inicio), int(fim) + 1):
                    if 1 <= p <= total_paginas:
                        paginas_alvo.add(p - 1) # O Python conta páginas a partir do zero
            except:
                continue
        else:
            if parte.isdigit():
                p = int(parte)
                if 1 <= p <= total_paginas:
                    paginas_alvo.add(p - 1)
                    
    lista_final = sorted(list(paginas_alvo))
    
    # Cria o PDF limpo só com as páginas escolhidas
    doc_novo = fitz.open()
    for num_pag in lista_final:
        doc_novo.insert_pdf(doc_original, from_page=num_pag, to_page=num_pag)
        
    doc_novo.save(caminho_saida, garbage=4, deflate=True)
    doc_novo.close()
    doc_original.close()

@app.post("/extrair_paginas")
async def extrair_paginas(arquivo: UploadFile = File(...), paginas: str = Form(...)):
    # Trava de segurança caso o usuário esqueça de digitar as páginas
    if not paginas:
        return {"erro": "Nenhuma página informada."}
        
    nome_seguro = secure_filename(arquivo.filename)
    caminho_temp = os.path.join(STORAGE, f"temp_ext_{nome_seguro}")
    nome_final = f"Extraido_{nome_seguro}"
    caminho_final = os.path.join(STORAGE, nome_final)
    
    with open(caminho_temp, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    try:
        processar_extracao(caminho_temp, caminho_final, paginas)
    except Exception as e:
        print(f"Erro na extração: {e}")
    finally:
        # Limpa o arquivo temporário do servidor
        if os.path.exists(caminho_temp):
            os.remove(caminho_temp)
            
    return {"nome_para_baixar": nome_final}

    # ---  DIVISOR DE PÁGINAS  ---

def processar_divisao(caminho_entrada, paginas_por_arquivo, nome_base):
    doc = fitz.open(caminho_entrada)
    total_paginas = len(doc)
    arquivos_gerados = []
    
    for i in range(0, total_paginas, paginas_por_arquivo):
        parte_num = (i // paginas_por_arquivo) + 1
        doc_novo = fitz.open()
        
        # Define onde começa e termina o corte
        fim = min(i + paginas_por_arquivo - 1, total_paginas - 1)
        doc_novo.insert_pdf(doc, from_page=i, to_page=fim)
        
        nome_parte = f"{nome_base}_Parte_{parte_num}.pdf"
        caminho_parte = os.path.join(STORAGE, nome_parte) # Salva direto no STORAGE
        
        doc_novo.save(caminho_parte, garbage=4, deflate=True)
        doc_novo.close()
        arquivos_gerados.append(nome_parte)
        
    doc.close()
    return arquivos_gerados

@app.post("/dividir_pdf")
async def dividir_pdf(arquivo: UploadFile = File(...), paginas_por_arquivo: int = Form(...)):
    if paginas_por_arquivo <= 0:
        return {"erro": "Número de páginas inválido."}
        
    nome_seguro = secure_filename(arquivo.filename)
    nome_sem_extensao = os.path.splitext(nome_seguro)[0]
    
    caminho_temp = os.path.join(STORAGE, f"temp_div_{nome_seguro}")
    
    with open(caminho_temp, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    arquivos_soltos = []
    try:
        arquivos_soltos = processar_divisao(caminho_temp, paginas_por_arquivo, nome_sem_extensao)
    except Exception as e:
        print(f"Erro na divisão por páginas: {e}")
    finally:
        if os.path.exists(caminho_temp):
            os.remove(caminho_temp)
            
    # Retorna a lista para o C# desenhar os botões
    return {"arquivos_multiplos": arquivos_soltos}

# --- DIVISOR POR TAMANHO EM MB  ---

def processar_divisao_tamanho(caminho_entrada, tamanho_max_mb, nome_base):
    # Descobre o total de páginas de forma leve
    doc_info = fitz.open(caminho_entrada)
    total_paginas = len(doc_info)
    doc_info.close()
    
    tamanho_max_bytes = tamanho_max_mb * 1024 * 1024
    parte_atual = 1
    pagina_inicial = 0
    arquivos_gerados = []
    
    while pagina_inicial < total_paginas:
        pagina_teste = pagina_inicial
        
        while pagina_teste < total_paginas:
            # Em vez de criar um PDF novo e "colar" páginas, abrimos o original
            # e usamos .select() para isolar o bloco (mantém a compactação nativa 100% intacta)
            doc_teste = fitz.open(caminho_entrada)
            doc_teste.select(list(range(pagina_inicial, pagina_teste + 1)))
            
            # Pesa na memória com lixo recolhido e compressão máxima
            buffer = doc_teste.write(garbage=4, deflate=True)
            tamanho_atual = len(buffer)
            doc_teste.close()
            
            if tamanho_atual > tamanho_max_bytes:
                if pagina_teste == pagina_inicial:
                    # Exceção: Se uma única página sozinha for maior que 1MB (ex: imagem pesada),
                    # ela é obrigada a passar sozinha para não travar o loop.
                    pagina_teste += 1
                break
                
            pagina_teste += 1
            
        # O fim do bloco oficial
        fim_bloco = pagina_teste - 1
        
        # Abre o original uma última vez para salvar o bloco definitivo no HD
        doc_final = fitz.open(caminho_entrada)
        doc_final.select(list(range(pagina_inicial, fim_bloco + 1)))
        
        nome_parte = f"{nome_base}_Parte_{parte_atual}.pdf"
        caminho_parte = os.path.join(STORAGE, nome_parte)
        
        doc_final.save(caminho_parte, garbage=4, deflate=True)
        doc_final.close()
        
        arquivos_gerados.append(nome_parte)
        
        pagina_inicial = pagina_teste
        parte_atual += 1
        
    return arquivos_gerados

@app.post("/dividir_pdf_tamanho")
async def dividir_pdf_tamanho(arquivo: UploadFile = File(...), tamanho_mb: float = Form(...)):
    if tamanho_mb <= 0:
        return {"erro": "Tamanho inválido."}
        
    nome_seguro = secure_filename(arquivo.filename)
    nome_sem_extensao = os.path.splitext(nome_seguro)[0]
    
    caminho_temp = os.path.join(STORAGE, f"temp_div_tam_{nome_seguro}")
    
    with open(caminho_temp, "wb") as f:
        shutil.copyfileobj(arquivo.file, f)
        
    arquivos_soltos = []
    try:
        arquivos_soltos = processar_divisao_tamanho(caminho_temp, tamanho_mb, nome_sem_extensao)
    except Exception as e:
        print(f"Erro na divisão por tamanho: {e}")
    finally:
        if os.path.exists(caminho_temp):
            os.remove(caminho_temp)
            
    # Retorna a lista para o C# desenhar os botões
    return {"arquivos_multiplos": arquivos_soltos}

# Esta rota recebe a lista de nomes de arquivos e cria um ZIP único para o "Baixar Todos"
@app.post("/zipar_arquivos")
async def zipar_arquivos(dados: dict):
    nomes = dados.get("arquivos", [])
    if not nomes:
        return {"erro": "Lista vazia"}
    
    # Cria um nome único para o arquivo ZIP usando o horário atual
    nome_zip = f"Processo_Completo_OAB_{int(time.time())}.zip"
    caminho_zip = os.path.join(STORAGE, nome_zip)
    
    # Monta o pacote ZIP com os PDFs que já estão na pasta STORAGE
    try:
        with zipfile.ZipFile(caminho_zip, 'w') as zipf:
            for nome in nomes:
                caminho_pdf = os.path.join(STORAGE, nome)
                if os.path.exists(caminho_pdf):
                    zipf.write(caminho_pdf, arcname=nome)
    except Exception as e:
        print(f"Erro ao criar ZIP: {e}")
        return {"erro": "Falha ao gerar pacote"}
                
    return {"nome_zip": nome_zip}



#CONVERTER IMAGENS JPG/PNG para PDF#


def processar_img_pdf(lista_caminhos, caminho_saida):
    try:
        doc_final = fitz.open()
        for caminho in lista_caminhos:
            if os.path.exists(caminho):
                # Abre a imagem e converte para um PDF em memória
                img = fitz.open(caminho)
                pdfbytes = img.convert_to_pdf()
                img_pdf = fitz.open("pdf", pdfbytes)
                
                # Insere no documento principal
                doc_final.insert_pdf(img_pdf)
                img.close()
                img_pdf.close()
        
        doc_final.save(caminho_saida, garbage=4, deflate=True)
        doc_final.close()
        return True
    except Exception as e:
        print(f"Erro ao converter imagens para PDF: {e}")
        return False    
@app.post("/img_para_pdf")
async def img_para_pdf(arquivos: List[UploadFile] = File(...)):
    nome_final = f"Imagens_Convertidas_{int(time.time())}.pdf"
    caminho_saida = os.path.join(STORAGE, nome_final)
    
    caminhos_temporarios = []
    
    try:
        for arq in arquivos:
            nome_limpo = secure_filename(arq.filename)
            caminho_temp = os.path.join(STORAGE, f"temp_img_{int(time.time())}_{nome_limpo}")
            with open(caminho_temp, "wb") as f:
                shutil.copyfileobj(arq.file, f)
            caminhos_temporarios.append(caminho_temp)
        
        sucesso = processar_img_pdf(caminhos_temporarios, caminho_saida)
        
        if sucesso and os.path.exists(caminho_saida):
            return {"nome_para_baixar": nome_final}
        else:
            return {"erro": "Falha ao gerar o PDF das imagens."}
    finally:
        for temp in caminhos_temporarios:
            if os.path.exists(temp):
                os.remove(temp)
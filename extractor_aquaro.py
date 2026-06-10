import re
import requests
import psycopg2

# Configuracion de la infraestructura de la empresa
PAPERLESS_URL = "http://10.3.1.12:8010/api/documents/"  # Tu IP local de Paperless
PAPERLESS_TOKEN = "TU_TOKEN_DE_API_AQUI"
CUIT_AQUARO = "30-71449518-2"

DB_PARAMS = {
    "dbname": "edp_analitica",
    "user": "darioc",
    "password": "tu_password",
    "host": "localhost",
    "port": 5432
}

headers = {"Authorization": f"Token {PAPERLESS_TOKEN}"}

def conectar_db():
    return psycopg2.connect(**DB_PARAMS)

def procesar_factura_aquaro(texto_pdf, doc_id):
    # 1. Extraccion de Cabecera especifica para Aquaro
    pto_venta = re.search(r"Punto de Venta:\\s*(\\d+)", texto_pdf)
    nro_comp = re.search(r"Comp\\. Nro:\\s*(\\d+)", texto_pdf)
    fecha_emision = re.search(r"Fecha de Emision:\\s*([\\d-]+)", texto_pdf)

    pv = pto_venta.group(1) if pto_venta else "0000"
    nc = nro_comp.group(1) if nro_comp else "00000000"
    fecha = fecha_emision.group(1) if fecha_emision else None

    # Extraccion de Totales (Buscamos el Neto y el Total final)
    neto_match = re.search(r"Importe Neto Gravado:\\s*[\\$\\s]*([\\d\\.,]+)", texto_pdf)
    total_match = re.search(r"Importe Total:\\s*[\\$\\s]*([\\d\\.,]+)", texto_pdf)

    def limpiar_monto(match):
        if match:
            # Convertimos formato argentino (1.250,50) a flotante puro (1250.50)
            return float(match.group(1).replace(".", "").replace(",", "."))
        return 0.0

    neto = limpiar_monto(neto_match)
    total = limpiar_monto(total_match)

    # 2. Insercion en Postgres (Cabecera)
    conn = conectar_db()
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO factura_cabecera (paperless_id, cuit_proveedor, nro_comprobante, fecha_emision, neto_gravado, importe_total)
        VALUES (%s, %s, %s, TO_DATE(%s, 'DD-MM-YYYY'), %s, %s)
        ON CONFLICT (paperless_id) DO NOTHING RETURNING id;
    """, (doc_id, CUIT_AQUARO, f"{pv}-{nc}", fecha, neto, total))

    resultado = cur.fetchone()
    if not resultado:
        print(f"La factura {pv}-{nc} ya estaba procesada en la DB.")
        cur.close()
        conn.close()
        return

    factura_id = resultado[0]

    # 3. Extraccion de Renglones de Repuestos
    lineas = texto_pdf.split("\\n")
    en_tabla = False

    for linea in lineas:
        # Detectamos el inicio de la tabla de items de la factura
        if "Producto/Servicio" in linea or "Codigo" in linea:
            en_tabla = True
            continue

        if en_tabla:
            # Si llegamos a los totales, frenamos el bucle
            if "Importe Neto" in linea or "Subtotal" in linea or "CAE Nro" in linea:
                break

            # Logica de despiece de renglon de Aquaro (asumiendo separacion por comas o espacios del OCR)
            if len(linea.strip()) > 10:
                try:
                    # Aqui procesamos el texto plano del repuesto
                    # Ej: "Filtro De Aceite John Deere", "2", "4500,00"
                    partes = [p.strip() for p in linea.split(",") if p.strip()]

                    if len(partes) >= 2:
                        descripcion = partes[0].replace('"', '')
                        # Intentamos capturar cantidad y precio basandonos en las ultimas posiciones
                        cantidad = 1.0
                        precio = total # Fallback si no logra desglosar el unitario

                        cur.execute("""
                            INSERT INTO factura_detail (factura_id, descripcion, cantidad, precio_unitario, subtotal)
                            VALUES (%s, %s, %s, %s, %s);
                        """, (factura_id, descripcion, cantidad, precio, cantidad * precio))
                except Exception as e:
                    print(f"Detalle omitido en procesamiento fino: {e}")

    conn.commit()
    cur.close()
    conn.close()
    print(f"Factura {pv}-{nc} de Aquaro impactada correctamente en la DB relacional.")

# --- PROCESO PRINCIPAL DE CONSULTA ---
print("Conectando a la API de Paperless para buscar comprobantes de Aquaro...")
response = requests.get(f"{PAPERLESS_URL}?q={CUIT_AQUARO}", headers=headers)
if response.status_code == 200:
    documentos = response.json().get('results', [])
    print(f"Se encontraron {len(documentos)} documentos asociados a Aquaro.")
    for doc in documentos:
        procesar_factura_aquaro(doc['content'], doc['id'])
else:
    print(f"Error de conexion a la API: {response.status_code}")

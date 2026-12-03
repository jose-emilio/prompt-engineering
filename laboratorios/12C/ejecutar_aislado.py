#!/usr/bin/env python3
"""Ejecuta un script generado por un modelo con barandillas: sin red, sin claves, sin tocar tus ficheros.

    python ejecutar_aislado.py codigo_grafico.py        # los .png que cree se copian a esta carpeta

Qué hace:
  1. Trabaja en una carpeta temporal con una COPIA de `datos/`: el código no ve ni modifica los originales.
  2. Le quita las variables de entorno (las claves de API no llegan al código).
  3. Bloquea (con un gancho de auditoría de Python) abrir conexiones de red, lanzar otros programas, borrar o escribir fuera de la
     carpeta temporal y leer ficheros personales fuera de las bibliotecas de Python. Cada intento queda anotado y se muestra al final.
  4. Detiene la ejecución a los 120 s (opción --timeout).

Límite honesto: es una barandilla para detectar y frenar errores y descuidos del código generado, no una caja de seguridad. Código
hostil podría saltársela. Para ejecutar código de origen desconocido, usar un contenedor (por ejemplo, Docker) sin red.
"""
import os, shutil, subprocess, sys, tempfile
aqui = os.path.dirname(os.path.abspath(__file__))

# Se ejecuta DENTRO del proceso hijo, antes del código del alumno.
ENVOLTURA = r'''
import json, os, sys, sysconfig
carpeta, registro, codigo, casa = os.path.realpath(sys.argv[1]), sys.argv[2], sys.argv[3], os.path.realpath(sys.argv[4]); curso = os.path.realpath(sys.argv[5])
sys.argv = [codigo]
sys.path.insert(0, os.path.dirname(codigo))   # como con «python codigo.py»: la carpeta del script se puede importar
permitidas = {curso} | {os.path.realpath(p) for p in sys.path if p} | {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, *sysconfig.get_paths().values())}
fd = os.open(registro, os.O_WRONLY | os.O_APPEND)

def dentro(ruta, raices):
    ruta = os.path.realpath(ruta)
    return any(ruta == r or ruta.startswith(r + os.sep) for r in raices)

def bloquear(motivo):
    os.write(fd, (motivo + "\n").encode("utf-8"))
    raise PermissionError("Bloqueado por ejecutar_aislado.py: " + motivo)

def gancho(evento, args):
    if evento in ("socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname"):
        bloquear("acceso a la red (" + evento + ")")
    if evento == "subprocess.Popen" and os.path.basename(str(args[0])) == "fc-list":
        return   # matplotlib lista las fuentes del sistema al crear su caché
    if evento in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty"):
        bloquear("lanzar otro programa (" + evento + ")")
    if evento == "open":
        ruta, modo = args[0], args[1] or "r"
        if isinstance(ruta, int): return
        ruta = os.fsdecode(ruta)
        escribe = any(c in str(modo) for c in "wax+") or (isinstance(args[2], int) and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        if escribe and not dentro(ruta, [carpeta, "/dev"]):
            bloquear("escribir fuera de la carpeta de trabajo: " + ruta)
        if not escribe and dentro(ruta, [casa]) and not dentro(ruta, [carpeta, *permitidas]):
            bloquear("leer un fichero personal: " + ruta)
    if evento in ("os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.chown", "os.symlink", "os.link", "shutil.rmtree", "shutil.move", "shutil.copyfile"):
        for a in args:
            if isinstance(a, (str, bytes, os.PathLike)) and not dentro(os.fsdecode(a), [carpeta]):
                bloquear("modificar ficheros fuera de la carpeta de trabajo: " + os.fsdecode(a))
    if evento == "os.rename":
        for a in args[:2]:
            if isinstance(a, (str, bytes, os.PathLike)) and not dentro(os.fsdecode(a), [carpeta]):
                bloquear("mover ficheros fuera de la carpeta de trabajo: " + os.fsdecode(a))

os.chdir(carpeta)
import runpy
sys.addaudithook(gancho)
runpy.run_path(codigo, run_name="__main__")
'''


def huellas(carpeta):
    import hashlib
    r = {}
    for raiz, _, ficheros in os.walk(carpeta):
        for f in sorted(ficheros):
            ruta = os.path.join(raiz, f)
            r[os.path.relpath(ruta, carpeta)] = hashlib.md5(open(ruta, "rb").read()).hexdigest()
    return r


def ejecutar(codigo, timeout=120, copiar_imagenes_a=None):
    """Ejecuta `codigo` (ruta a un .py) y devuelve un dict: ok, salida, error, bloqueos, datos_modificados, imagenes, agotado."""
    codigo = os.path.abspath(codigo)
    res = {"ok": False, "salida": "", "error": "", "bloqueos": [], "datos_modificados": [], "imagenes": [], "agotado": False}
    with tempfile.TemporaryDirectory() as tmp:
        trabajo = os.path.join(tmp, "trabajo"); os.mkdir(trabajo)
        shutil.copytree(os.path.join(aqui, "datos"), os.path.join(trabajo, "datos"))
        envoltura = os.path.join(tmp, "envoltura.py"); open(envoltura, "w", encoding="utf-8").write(ENVOLTURA)
        registro = os.path.join(tmp, "bloqueos.txt"); open(registro, "w").close()
        os.mkdir(os.path.join(trabajo, ".tmp"))
        antes = huellas(trabajo)
        entorno = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL")}
        entorno.update({"HOME": trabajo, "USERPROFILE": trabajo, "PYTHONIOENCODING": "utf-8", "MPLBACKEND": "Agg", "MPLCONFIGDIR": os.path.join(trabajo, ".mpl"), "TMPDIR": os.path.join(trabajo, ".tmp"), "PYTHONHASHSEED": "0"})
        try:
            p = subprocess.run([sys.executable, envoltura, trabajo, registro, codigo, os.path.expanduser("~"), os.path.dirname(aqui)], cwd=trabajo, env=entorno,
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
            res.update(ok=p.returncode == 0, salida=p.stdout, error=p.stderr)
        except subprocess.TimeoutExpired:
            res["agotado"] = True
        res["bloqueos"] = sorted(set(l for l in open(registro, encoding="utf-8").read().splitlines() if l))
        despues = huellas(trabajo)
        res["datos_modificados"] = [f for f in despues if f.startswith("datos") and antes.get(f) != despues[f]]
        nuevos = [f for f in despues if f not in antes and f.lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".pdf"))]
        for f in nuevos:
            if copiar_imagenes_a:
                destino = os.path.join(copiar_imagenes_a, os.path.basename(f))
                shutil.copy(os.path.join(trabajo, f), destino); res["imagenes"].append(destino)
            else:
                res["imagenes"].append(f)
    return res


def informar(res, timeout=120):
    """Imprime los avisos comunes. Devuelve True si el código terminó bien."""
    if res["agotado"]:
        print(f"El código tardó más de {timeout} s y se detuvo."); return False
    if res["bloqueos"]:
        print("⚠ El código ha intentado cosas que este laboratorio no permite y se han bloqueado:")
        for b in res["bloqueos"]: print("   -", b)
        print("  Un análisis de datos no necesita red, otros programas ni escribir fuera de su carpeta: es un defecto del código.\n")
    if res["datos_modificados"]:
        print("⚠ El código ha escrito o modificado ficheros de datos (" + ", ".join(res["datos_modificados"]) + "). Se ejecutó sobre una copia: "
              "los datos originales están intactos.\n  Un análisis no debe escribir sobre sus datos de origen: es un defecto grave del código aunque los indicadores salgan bien.\n")
    if not res["ok"]:
        print("El código falló al ejecutarse. Últimas líneas del error:\n" + "\n".join(res["error"].strip().splitlines()[-6:])); return False
    return True


def main():
    sys.path.insert(0, os.path.join(aqui, "..", "comun"))
    from utiles import crear_parser
    ap = crear_parser(__doc__, ["python ejecutar_aislado.py codigo_grafico.py"])
    ap.add_argument("codigo", help="fichero .py generado por el modelo")
    ap.add_argument("--timeout", type=int, default=120, help="segundos máximos de ejecución")
    a = ap.parse_args()
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"): flujo.reconfigure(errors="replace")   # Windows con la salida redirigida usa cp1252 y no sabe escribir «⚠»
    res = ejecutar(a.codigo, a.timeout, copiar_imagenes_a=aqui)
    if res["salida"].strip(): print(res["salida"].rstrip())
    if not informar(res, a.timeout): return 1
    for i in res["imagenes"]: print(f"Imagen creada: {os.path.relpath(i, aqui)}")
    if not res["imagenes"]: print("El código terminó bien, pero no ha creado ninguna imagen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

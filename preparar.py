"""Prepara el mapa y las rutas de la España peninsular para usarlos sin internet en RutaRadar."""
import datetime, email.utils, glob, hashlib, json, os, shutil, sqlite3, struct, subprocess, sys, tarfile, urllib.request

import valhalla

AQUI = os.path.dirname(os.path.abspath(__file__)).replace('\\', '/')
URL = 'https://download.geofabrik.de/europe/spain-latest.osm.pbf'
TROZO = 1_000_000_000  # GitHub no admite ficheros de 2 GB o más
NUCLEOS = os.cpu_count() or 4
MINIMO = {'mapa.pmtiles': 1_000_000_000, 'rutas.tar': 1_700_000_000}


def abrir(url, metodo='GET'):
    return urllib.request.urlopen(urllib.request.Request(url, method=metodo, headers={'User-Agent': 'mapas-sin-internet'}), timeout=60)


def version_nueva():
    """La fecha de los datos que hay ahora en internet."""
    with abrir(URL, 'HEAD') as r:
        return email.utils.parsedate_to_datetime(r.headers['Last-Modified']).strftime('%Y-%m-%d')


def sha(ruta):
    h = hashlib.sha256()
    with open(ruta, 'rb') as f:
        while b := f.read(1 << 22):
            h.update(b)
    return h.hexdigest()


def repartir(version):
    """Parte los ficheros en trozos y apunta en estado.json cómo se juntan."""
    os.makedirs(AQUI + '/listo', exist_ok=True)
    e = {'version': version}
    for n, f in (('mapa', 'mapa.pmtiles'), ('rutas', 'rutas.tar')):
        p, partes = f'{AQUI}/trabajo/{f}', []
        e[n] = {'bytes': os.path.getsize(p), 'sha': sha(p), 'partes': partes}
        with open(p, 'rb') as s:
            while b := s.read(1 << 22):
                if not partes or partes[-1]['bytes'] + len(b) > TROZO:
                    partes.append({'fichero': f'{f}.{len(partes):02d}', 'bytes': 0})
                with open(f"{AQUI}/listo/{partes[-1]['fichero']}", 'ab') as d:
                    d.write(b)
                partes[-1]['bytes'] += len(b)
        os.remove(p)
    with open(AQUI + '/listo/estado.json', 'w', encoding='utf-8') as d:
        json.dump(e, d)
    return e


def descargar(paso):
    with abrir(URL + '.md5') as r:
        md5 = r.read().split()[0].decode()
    destino, parte = AQUI + '/trabajo/espana.osm.pbf', AQUI + '/trabajo/nuevo.pbf'
    h, hecho = hashlib.md5(), 0
    with abrir(URL) as r, open(parte, 'wb') as s:
        total = int(r.headers['Content-Length'])
        fecha = email.utils.parsedate_to_datetime(r.headers['Last-Modified']).strftime('%Y-%m-%d')
        while b := r.read(1 << 20):
            s.write(b); h.update(b); hecho += len(b)
            paso(f'Descargando España: {100 * hecho // total} %')
    if h.hexdigest() != md5:
        raise RuntimeError('La descarga ha llegado dañada')
    os.replace(parte, destino)
    return fecha


def final(nombre):
    with open(f'{AQUI}/trabajo/{nombre}.log', encoding='utf-8', errors='replace') as f:
        return f.read()[-3000:]


def programa(nombre, *mas):
    exe = glob.glob(f'{os.path.dirname(valhalla.__file__)}/bin/{nombre}*')[0]
    with open(f'{AQUI}/trabajo/{nombre}.log', 'wb') as log:
        r = subprocess.run([exe, '-c', AQUI + '/trabajo/config.json', *mas], stdout=log, stderr=log)
    if r.returncode:
        raise RuntimeError(f'{nombre} ha fallado ({r.returncode})\n' + final(nombre))


def poner_pais(fichero):
    """El extracto no trae el contorno de España: se añade un recuadro, o las rotondas se contarían mal."""
    d = sqlite3.connect(fichero)
    if d.execute("select 1 from admins where admin_level=2 and iso_code='ES'").fetchone():
        d.close(); return
    tr = d.execute("select name,sql from sqlite_master where type='trigger' and tbl_name='admins'").fetchall()
    cols = [r[1] for r in d.execute('pragma table_info(admins)')]
    fila = dict(zip(cols, d.execute("select * from admins where iso_code='AN'").fetchone()))
    srid = struct.unpack_from('<i', fila['geom'], 2)[0]
    x0, y0, x1, y1 = -19.0, 27.0, 5.5, 44.5
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    fila.update(geom=b'\0\1' + struct.pack('<i4d', srid, x0, y0, x1, y1) + b'\x7c' + struct.pack('<II', 6, 1) + b'\x69' + struct.pack('<III', 3, 1, 5)
                + b''.join(struct.pack('<2d', *p) for p in pts) + b'\xfe', admin_level=2, iso_code='ES', name='España', name_en='Spain', parent_admin=None)
    for n, _ in tr:
        d.execute(f'drop trigger "{n}"')
    n = d.execute(f"insert into admins({','.join(cols)}) values({','.join('?' * len(cols))})", [fila[c] for c in cols]).lastrowid
    d.execute('update admins set parent_admin=? where admin_level=4', (n,))
    if not d.execute('select 1 from idx_admins_geom where pkid=?', (n,)).fetchone():
        d.execute('insert into idx_admins_geom values(?,?,?,?,?)', (n, x0, x1, y0, y1))
    for _, s in tr:
        d.execute(s)
    d.commit(); d.close()


def fuera(nivel, i):
    """Baleares, Ceuta y Melilla no se llevan."""
    s = {1: 1, 2: .25}.get(nivel)
    if not s:
        return False
    c = int(360 / s); la = -90 + (i // c) * s; lo = -180 + (i % c) * s
    return (lo >= 1 and 38 <= la < 40) or (lo >= 3 and 40 <= la < 40.5) or la < 35.75 or (nivel == 1 and la == 35) or (nivel == 2 and la < 36 and -5.5 <= lo < -5.25)


def hacer_rutas(pbf):
    t = AQUI + '/trabajo'
    with open(AQUI + '/fuentes/config.json') as f:
        c = json.load(f)
    c['mjolnir'].update(tile_dir=t + '/tiles', tile_extract=t + '/no.tar', admin=t + '/admin.sqlite', concurrency=NUCLEOS,
                        default_speeds_config=AQUI + '/fuentes/default_speeds.json')
    with open(t + '/config.json', 'w') as f:
        json.dump(c, f)
    os.makedirs(t + '/tiles')
    programa('valhalla_build_admins', pbf)
    poner_pais(t + '/admin.sqlite')
    programa('valhalla_build_tiles', pbf)
    with tarfile.open(t + '/rutas.tar', 'w', format=tarfile.USTAR_FORMAT) as s:
        for p in sorted(glob.glob(t + '/tiles/**/*.gph', recursive=True)):
            r = os.path.relpath(p, t + '/tiles').replace('\\', '/'); n = r[:-4].split('/')
            if not fuera(int(n[0]), int(''.join(n[1:]))):
                s.add(p, arcname=r)


def hacer_mapa(pbf):
    f = '../fuentes/'  # Planetiler no entiende las rutas que empiezan por C:
    with open(AQUI + '/trabajo/mapa.log', 'wb') as log:
        r = subprocess.run(['java', '-Xmx7g', '-jar', AQUI + '/planetiler.jar', '--osm_path=' + os.path.relpath(pbf, AQUI + '/trabajo').replace('\\', '/'),
                            f'--polygon={f}peninsula.poly', f'--water_polygons_path={f}agua.parquet', f'--natural_earth_path={f}natural_earth.zip',
                            f'--lake_centerlines_path={f}lagos.parquet', '--download=false', '--fetch-wikidata=false', '--languages=es', '--maxzoom=14',
                            f'--threads={NUCLEOS}', '--tmpdir=tmp', '--output=mapa.pmtiles', '--force'],
                           cwd=AQUI + '/trabajo', stdout=log, stderr=log)
    if r.returncode:
        raise RuntimeError(f'El mapa ha fallado ({r.returncode})\n' + final('mapa'))


def comprobar(n):
    """Que lo preparado sirva, antes de publicarlo."""
    p = f'{AQUI}/trabajo/{n}'
    if os.path.getsize(p) < MINIMO[n]:
        raise RuntimeError(f'{n} sale mucho más pequeño de lo normal: {os.path.getsize(p)}')
    if n == 'mapa.pmtiles':
        with open(p, 'rb') as f:
            if f.read(8) != b'PMTiles\x03':
                raise RuntimeError('El mapa preparado no es válido')
    else:
        r = subprocess.run([sys.executable, AQUI + '/probar_rutas.py', p], capture_output=True, text=True)
        print(r.stdout, flush=True)
        if r.returncode:
            raise RuntimeError('Las rutas preparadas no salen bien\n' + r.stderr[-2000:])


def paso(p, antes=['']):
    if p.split(':')[0] != antes[0]:
        antes[0] = p.split(':')[0]
        print(datetime.datetime.now().strftime('%H:%M:%S'), antes[0], f"(libres {shutil.disk_usage(AQUI).free / 1e9:.0f} GB)", flush=True)


def preparar(que):
    """'mapa' o 'rutas': deja el resultado y su fecha en salida/."""
    n, hacer = {'mapa': ('mapa.pmtiles', hacer_mapa), 'rutas': ('rutas.tar', hacer_rutas)}[que]
    t = AQUI + '/trabajo'
    shutil.rmtree(t, ignore_errors=True); os.makedirs(t)
    version = descargar(paso)
    paso(f'Preparando: {que}'.replace(':', ''))
    hacer(t + '/espana.osm.pbf')
    paso('Comprobando')
    comprobar(n)
    os.makedirs(AQUI + '/salida', exist_ok=True)
    os.replace(f'{t}/{n}', f'{AQUI}/salida/{n}')
    with open(f'{AQUI}/salida/{que}.fecha', 'w') as f:
        f.write(version)
    paso('Hecho')


def juntar():
    """Con las dos partes en trabajo/, deja en listo/ lo que se publica."""
    fechas = []
    for que in ('mapa', 'rutas'):
        with open(f'{AQUI}/trabajo/{que}.fecha') as f:
            fechas.append(f.read())
    print(repartir(min(fechas)))


if __name__ == '__main__':
    try:
        juntar() if sys.argv[1] == 'juntar' else preparar(sys.argv[1])
    except Exception as e:
        # Así el motivo se ve en la página de la tarea.
        texto = f'{type(e).__name__}: {e}'.replace('%', '%25').replace('\r', '').replace('\n', '%0A')
        print('::error::' + texto[:60] + ' … ' + texto[-3500:], flush=True)
        raise

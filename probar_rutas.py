"""Calcula unos viajes con las rutas preparadas y mira que los kilómetros sean los de siempre."""
import json, os, sys
from valhalla import Actor
AQUI = os.path.dirname(os.path.abspath(__file__))
with open(AQUI + '/fuentes/config.json') as f:
    c = json.load(f)
c['mjolnir'].update(tile_extract=os.path.abspath(sys.argv[1]).replace('\\', '/'), tile_dir='C:/no')
a = Actor(c)
P = {'Malaga': (36.7196, -4.4200), 'Madrid': (40.4168, -3.7038), 'Barcelona': (41.3874, 2.1686), 'Coruna': (43.3623, -8.4115), 'Vigo': (42.2406, -8.7207), 'Badajoz': (38.8794, -6.9707), 'Sevilla': (37.3886, -5.9823)}
for x, y, km in (('Malaga', 'Madrid', 535), ('Malaga', 'Barcelona', 964), ('Coruna', 'Vigo', 158), ('Badajoz', 'Sevilla', 249)):
    r = json.loads(a.route(json.dumps({'locations': [{'lat': P[k][0], 'lon': P[k][1]} for k in (x, y)], 'costing': 'auto'})))['trip']['summary']['length']
    print(x, y, round(r))
    assert .85 * km < r < 1.15 * km

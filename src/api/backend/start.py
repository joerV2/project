"""Read one private TOML file, start one API worker inside Pterodactyl."""
import os, tomllib
from pathlib import Path
from sqlalchemy.engine import URL
import uvicorn

root = Path(__file__).resolve().parents[1]
with (root/'private'/'settings.toml').open('rb') as f:
    cfg=tomllib.load(f)
db=cfg['database']; auth=cfg['auth']; admin=cfg['bootstrap_admin']; server=cfg['server']
for name,value in [('database.host',db['host']),('database.password',db['password']),('auth.jwt_secret',auth['jwt_secret'])]:
    if not value or value.startswith('CHANGE_'): raise SystemExit('Заполните '+name+' в private/settings.toml')
if len(auth['jwt_secret'])<32: raise SystemExit('JWT secret: минимум 32 символа')
if admin['email'].startswith('CHANGE_') or admin['password'].startswith('CHANGE_'): raise SystemExit('Заполните bootstrap_admin или очистите оба значения')
if not auth['allow_public_register'] and (not auth['register_invite'] or auth['register_invite'].startswith('CHANGE_')): raise SystemExit('Заполните register_invite')
if auth['allow_public_register'] and auth['register_invite']: raise SystemExit('При открытой регистрации очистите register_invite')
url=URL.create('postgresql+psycopg',username=db['user'],password=db['password'],host=db['host'],port=int(db['port']),database=db['name'],query={'sslmode':db.get('sslmode','prefer')})
os.environ.update(DATABASE_URL=url.render_as_string(hide_password=False),JWT_SECRET=auth['jwt_secret'],ALLOW_PUBLIC_REGISTER=str(auth['allow_public_register']).lower(),REGISTER_INVITE=auth['register_invite'],BOOTSTRAP_ADMIN_EMAIL=admin['email'],BOOTSTRAP_ADMIN_PASSWORD=admin['password'],CORS_ORIGINS=','.join(server['cors_origins']),LLM_CONFIG_DIR=str(root/'config'))
# No legacy admin bearer key from the container environment.
os.environ.pop('BRIDGE_ADMIN_KEY',None)
port=int(server['port'])
if os.getenv('SERVER_PORT') and int(os.environ['SERVER_PORT'])!=port: raise SystemExit('server.port не совпадает с allocation SERVER_PORT')
from app.main import factory
uvicorn.run(factory(),host='0.0.0.0',port=port,workers=1,proxy_headers=bool(server['trusted_proxy_ips']),forwarded_allow_ips=server['trusted_proxy_ips'],access_log=False)

# Arranque automatico con launchd

Estos LaunchAgents hacen que macOS ejecute los agentes de paper trading al iniciar sesion y mientras el Mac este despierto:

- `com.david.papertrading.conservative`: comprueba cada 5 minutos si toca una ronda conservadora; la ejecuta como maximo una vez por hora.
- `com.david.papertrading.shortterm`: una ronda agresiva cada 5 minutos.
- `com.david.papertrading.dashboard`: mantiene disponible el dashboard local en `http://127.0.0.1:8000`.

Los logs se guardan en `logs/`.

Limitacion importante: si el Mac esta apagado o dormido, no se ejecutan rondas. Al despertar y volver a tener la sesion activa, macOS retoma los intervalos.

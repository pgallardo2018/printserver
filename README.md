# Servidor de etiquetas Zebra para Raspberry Pi 5

Conecta tu Zebra ZD888 por USB a la Pi y envíale etiquetas desde el navegador, HTTP, TCP 9100 o CUPS/IPP. Este paquete envía los bytes directamente a la impresora: **no convierte PDF, Word ni imágenes a ZPL**. Para imprimir desde una aplicación que no genera ZPL, usa el controlador Zebra compatible con tu modelo.

## Instalar e imprimir la primera etiqueta

1. Prepara una Raspberry Pi 5 con **Raspberry Pi OS Bookworm de 64 bits**, conexión a tu red local y acceso a Internet para instalar paquetes. Conecta la Zebra directamente por USB, enciéndela y carga etiquetas. La prueba está hecha para **50 mm de ancho × 30 mm de alto, con 3 mm de separación entre etiquetas, a 203 dpi**.
2. Desde tu computador, copia el archivo a la Pi por SSH (activa SSH en Raspberry Pi Imager o en la configuración de la Pi antes de usarlo). Reemplaza `tu_usuario` y `192.168.1.50` por tu usuario e IP de la Pi. En la Pi puedes ver la IP con `hostname -I`.

   ```sh
   scp zebra-printserver-v1.tar.gz tu_usuario@192.168.1.50:~/
   ssh tu_usuario@192.168.1.50
   tar -xzf zebra-printserver-v1.tar.gz
   cd zebra-printserver
   sudo ./install.sh
   ```

   Si bajaste el ZIP, descomprímelo en la Pi en lugar de usar `tar`. Puedes volver a ejecutar el instalador sin duplicar la cola ni perder tu configuración. Si hay varias Zebra conectadas, el instalador mostrará sus URI: vuelve a ejecutarlo con la URI elegida entre comillas.
3. En un navegador de la misma red, entra a **http://192.168.1.50:8081**, abre **Avanzado** y pulsa **Imprimir etiqueta de prueba**. También puedes pegar tu ZPL en esa sección y pulsar **Enviar ZPL**. Si no conoces la IP, prueba `http://<nombre-de-la-pi>.local:8081` en clientes con mDNS.
4. Comprueba que salga una etiqueta con el nombre de la Pi, el código de barras y el QR. Un trabajo aceptado por CUPS queda encolado; eso **no** confirma que haya salido papel.

## Etiquetas de 50 × 30 mm con separación de 3 mm

En una Zebra de 203 dpi, usa `^PW400` para el ancho y `^LL240` para el alto. Los **3 mm de separación** no se suman al alto imprimible: `^MNY` selecciona la detección de la separación por el sensor.

Al cargar este formato por primera vez o cambiar de rollo a otro formato, calibra el sensor si la impresora no detecta bien las etiquetas. Con el rollo cargado, envía `~JC` si tu firmware admite el comando (puede avanzar varias etiquetas):

```sh
PI=192.168.1.50
curl -fsS -H 'Content-Type: text/plain' --data-binary '~JC' "http://$PI:8081/print"
curl -fsS -X POST "http://$PI:8081/test"
```

Guarda este ejemplo como `etiqueta-50x30.zpl` para imprimir tu propia etiqueta:

```zpl
^XA
^CI28
^PW400
^LL240
^MNY
^LH0,0
^FO20,20^A0N,30,25^FDProducto de prueba^FS
^FO24,78^BY2,3,65^BCN,65,Y,N,N^FD123456^FS
^XZ
```

```sh
curl -fsS -H 'Content-Type: text/plain' --data-binary @etiqueta-50x30.zpl "http://$PI:8081/print"
```

Si ya instalaste una versión anterior, desde la carpeta con el código actualizado copia solo la etiqueta de prueba: `sudo install -m 0644 test-label.zpl /usr/local/lib/zebra-printserver/test-label.zpl`. No es necesario reiniciar el servicio.

## Imprimir etiquetas de monodosis de café

En la página inicial, completa **Tostador, Origen, Variedad, Proceso, Fecha de Tueste y Gramos**. Elige de 1 a 100 **Copias**, revisa la vista previa orientativa y pulsa **Imprimir etiqueta**. Se imprime en el mismo formato de 50 × 30 mm. La fecha empieza con la de hoy y se imprime como DD-MM-AAAA; el navegador recuerda los datos de tu último envío, pero no guarda el token.

Si el servidor requiere un token, ingrésalo en **Avanzado** antes de enviar. Para enviar la misma etiqueta desde una terminal:

```sh
PI=192.168.1.50
curl -fsS -H 'Content-Type: application/json' \
  --data '{"roaster":"Café Altura","origin":"Huila, Colombia","variety":"Pink Bourbon","process":"Lavado","roast_date":"2026-12-04","grams":18,"copies":2}' \
  "http://$PI:8081/coffee"
```

Envía la fecha en formato AAAA-MM-DD, `grams` como número (hasta dos decimales) y, opcionalmente, `copies` como entero (por defecto 1). Los textos se ajustan a la etiqueta; el formulario admite hasta 28 caracteres por campo y la API recorta los textos más largos.

Para agregar el formulario en una Pi ya instalada, desde la carpeta con el código actualizado ejecuta:

```sh
sudo install -m 0644 zebra_printserver.py /usr/local/lib/zebra-printserver/zebra_printserver.py
sudo systemctl restart zebra-printserver
```

Esto conserva `/etc/zebra-printserver.conf` y el puerto actual. Si tampoco actualizaste la etiqueta de prueba a 50 × 30 mm, copia `test-label.zpl` como se indica arriba.

## Enviar trabajos desde otros equipos

### HTTP (Linux, macOS o Windows con curl)

```sh
PI=192.168.1.50
curl -fsS "http://$PI:8081/status"
curl -fsS -X POST "http://$PI:8081/test"
curl -fsS -H 'Content-Type: text/plain' --data-binary @mi-etiqueta.zpl "http://$PI:8081/print"
curl -fsS -H 'Content-Type: application/json' \
  --data '{"zpl":"^XA^FO20,20^A0N,35,35^FDHola Zebra^FS^XZ","copies":2}' \
  "http://$PI:8081/print"
```

Los ejemplos usan una terminal tipo Bash. En Windows PowerShell usa `curl.exe` y reemplaza `$PI` en la URL por la IP de la Pi; también puedes usar la página web. El endpoint acepta hasta 1 MiB y permite 1 a 100 copias en JSON. `/status` devuelve el estado que conoce CUPS, no necesariamente el estado físico de la impresora.

### TCP 9100 (JetDirect/RAW)

- **Windows:** agrega una impresora manualmente mediante una dirección TCP/IP. Usa la IP de la Pi y un puerto **Standard TCP/IP Port**, protocolo **RAW**, puerto **9100**. Si Windows no detecta el puerto o muestra la impresora sin conexión, desmarca **Estado SNMP habilitado** en la configuración del puerto. Elige un controlador Zebra **ZPL** que coincida con tu modelo, la resolución y el tamaño del papel.
- **Linux:** `nc -N 192.168.1.50 9100 < mi-etiqueta.zpl` (Netcat OpenBSD, disponible como `netcat-openbsd` en Debian). **macOS:** `nc -N 192.168.1.50 9100 < mi-etiqueta.zpl` si tu versión admite `-N`; si no, usa HTTP o CUPS/IPP.
- Cada conexión representa un trabajo: el cliente debe cerrar el lado de escritura para enviarlo. El servidor no admite SNMP ni consultas bidireccionales Zebra por TCP. Límite: 1 MiB y 15 segundos por trabajo.

### CUPS/IPP (macOS y Linux)

- URL de la cola: `http://192.168.1.50:631/printers/zebra` (o `ipp://192.168.1.50:631/printers/zebra` en un cliente IPP).
- Para enviar un archivo ZPL sin conversión desde una terminal con el cliente CUPS:

  ```sh
  lp -h 192.168.1.50:631 -d zebra -o raw mi-etiqueta.zpl
  ```

- La cola es RAW, no AirPrint: no esperes que todos los asistentes de impresoras la descubran o puedan imprimir documentos comunes. Si el asistente no acepta una cola RAW, usa el navegador, el comando de arriba o un controlador ZPL con un puerto de red.

## Configuración y seguridad

`sudoedit /etc/zebra-printserver.conf` permite cambiar `http_port`, `tcp_port`, `bind` (dirección IPv4 local), `queue` (cola CUPS ya creada; el instalador crea `zebra`) y `api_token` (opcional). Aplica los cambios con `sudo systemctl restart zebra-printserver`. El instalador conserva el archivo de configuración si ya existe.

Con `api_token` configurado, ingrésalo en el campo **Token de API** de la sección **Avanzado** o agrega a tus comandos `curl` el encabezado `-H "Authorization: Bearer $ZEBRA_TOKEN"`. Se requiere en `/status`, `/print`, `/test` y `/coffee`.

**Úsalo solo en una LAN de confianza.** HTTP y TCP 9100 escuchan en todas las interfaces IPv4 por defecto. El token viaja sin cifrar y no protege TCP 9100 ni IPP. No reenvíes estos puertos desde Internet. En una red compartida, restringe la entrada a los equipos autorizados mediante firewall o una red aislada. Cambiar `bind` solo afecta HTTP y TCP 9100, no la configuración de CUPS. El instalador no habilita administración remota de CUPS.

## Si no imprime

- **No detecta USB:** comprueba que la Zebra aparece en `lsusb` y luego ejecuta `sudo lpinfo -v`; busca una URI que empiece con `usb://Zebra`. Prueba otro cable/puerto y vuelve a ejecutar el instalador. Si otro proceso reclama el dispositivo, revisa `lsmod | grep usblp` y, si está instalado, `systemctl status ipp-usb`. No desactives módulos o servicios globalmente si otras impresoras los ocupan.
- **Permisos o cola detenida:** en la Pi ejecuta `lpstat -p zebra -l`, `lpstat -v zebra` y `lpstat -o zebra`. Revisa `sudo journalctl -u cups -u zebra-printserver -n 80 --no-pager`. CUPS abre el USB; no des permisos generales al dispositivo ni corras el servidor Python como root. Después de corregir el problema, usa `sudo cupsenable zebra` y `sudo cupsaccept zebra` si corresponde.
- **El servicio se reinicia con «Address already in use» o «está en uso»:** revisa `sudo journalctl -u zebra-printserver -n 20 --no-pager` y busca el proceso con `sudo ss -ltnp | grep :8081` (reemplaza `8081` por el puerto del aviso). Un proceso en `127.0.0.1` también puede bloquear ese puerto si Zebra escucha en `0.0.0.0`. Edita `sudoedit /etc/zebra-printserver.conf`, cambia `http_port` o `tcp_port` por un puerto libre y ejecuta `sudo systemctl restart zebra-printserver`. Las instalaciones anteriores conservan su configuración: si tienes `http_port = 8080` y está ocupado, cambia a `http_port = 8081` si está libre; no necesitas reinstalar.
- **No carga el navegador:** prueba `curl -fsS http://localhost:8081/status` en la Pi; revisa `systemctl status zebra-printserver`, el puerto configurado y si ambos equipos están en la misma red (algunas redes de invitados aíslan a sus clientes).
- **Valores de tamaño o impresión corrida:** `^PW` es el ancho en puntos y `^LL` el alto. A 203 dpi hay unos 8 puntos por mm. Adapta también las coordenadas de los campos. Si se saltan etiquetas o no detecta los espacios, revisa el tipo de medio y sigue los pasos de calibración de arriba o el manual de tu Zebra.
- **Página en blanco o texto incorrecto:** verifica que tu modelo/firmware acepte ZPL y que las etiquetas térmicas estén puestas del lado correcto. Si la etiqueta sale correctamente desde la página pero falla desde Windows, revisa el controlador, que esté seleccionado RAW (no LPR) y que el formato de papel sea correcto.
- **Advertencia de CUPS sobre RAW:** es esperable en CUPS 2.4 de Bookworm. Si tu sistema ya no admite colas RAW, este instalador no puede crear la cola. No hay que seleccionar ni instalar un controlador genérico en la Pi.

## Desinstalar

En la carpeta extraída, ejecuta `sudo ./uninstall.sh`. Se quitan el servicio y la cola `zebra` creada por el instalador, junto con sus trabajos pendientes. Se conservan CUPS, Avahi, las otras colas, los ajustes globales de CUPS y `/etc/zebra-printserver.conf`.

## Pruebas sin impresora

Desde la carpeta extraída: `python3 -m unittest -v`. Las pruebas no requieren CUPS ni una impresora USB.

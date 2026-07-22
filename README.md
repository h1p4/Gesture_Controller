# Daily GitHub Uploader

Sube un archivo por dia desde una carpeta local a un repositorio de GitHub,
hasta subirlos todos. Pensado para correr solo, una vez al dia, via el
Programador de tareas de Windows.

**Importante**: la carpeta que pongas en `source_directory` se convierte
directamente en el repositorio git. Los archivos NO se mueven ni se copian a
otro lado (salvo que uses `target_subfolder`), se quedan donde estan y se
van subiendo de a uno.

## Requisitos

- Python 3.8+ (ya detectado en este equipo).
- Git instalado y accesible desde la terminal (`git --version`).
- Un Personal Access Token de GitHub con permiso `repo`
  (GitHub -> Settings -> Developer settings -> Personal access tokens).

## Configuracion (una sola vez)

1. Editar `config.local.json` (este archivo **no se sube a GitHub**, ya esta
   en `.gitignore`) y completar:
   - `source_directory`: carpeta con los archivos a subir. **Esta carpeta se
     va a convertir en un repositorio git** (se le crea una subcarpeta oculta
     `.git`). Los archivos que ya tenes ahi no se tocan ni se mueven.
   - `repo_remote_url`: URL https del repo, ej.
     `https://github.com/tu_usuario/tu_repo.git`. Tiene que ser un repo vacio
     o uno que ya uses solo para esto (ver aviso de seguridad mas abajo).
   - `github_username`: tu usuario de GitHub.
   - `github_token`: tu Personal Access Token.
   - `github_branch`: rama destino (normalmente `main`).
   - `target_subfolder`: opcional. Si lo dejas vacio (recomendado), cada
     archivo se sube tal cual, desde su ubicacion actual. Si le pones un
     nombre, el script copia (no mueve) el archivo a esa subcarpeta dentro
     del repo antes de subirlo — el original en `source_directory` queda
     intacto.
   - `max_retries_per_file`: cuantas veces reintentar un archivo que falla
     antes de omitirlo automaticamente (default 5).

2. **Orden de subida**: los archivos se suben en orden alfabetico. Si el
   orden te importa, nombralos con prefijo numerico, ej. `01_archivo.pdf`,
   `02_archivo.pdf`, etc.

3. **Aviso de seguridad**: si `source_directory` ya es un repositorio git de
   otra cosa (con un remoto `origin` distinto al configurado), el script se
   niega a tocarlo y avisa por log — para no mezclar historiales ni pushear
   a un repo equivocado. Usa una carpeta nueva o dedicada a este proposito.

## Probar manualmente

```powershell
python daily_uploader.py
```

La primera vez inicializa el repo git dentro de `source_directory` (sin
mover nada) y sube el primer archivo pendiente. Si lo volves a correr el
mismo dia, no hace nada (ya subio el de hoy). Al dia siguiente sube el
siguiente archivo pendiente, y asi hasta que no quede ninguno.

## Automatizar (subida diaria sin intervencion)

```powershell
.\setup_task_scheduler.ps1 -Time "09:00"
```

Esto crea una tarea llamada `DailyGitHubUploader` en el Programador de tareas
de Windows que corre el script todos los dias a esa hora.

**Si la PC esta apagada o dormida a esa hora**: la tarea se configura con
`StartWhenAvailable`, asi que Windows la ejecuta automaticamente apenas
prendas el equipo (no hace falta que este encendida justo a la hora
programada). El script es seguro de correr tarde o mas de una vez el mismo
dia: solo sube el archivo del dia una vez y no hace nada si ya lo hizo.

Esto cubre "la PC estaba apagada", pero no un apagado prolongado (varios
dias sin prender la maquina): en ese caso, al prenderla se sube el archivo
pendiente de ESE dia, y los dias siguientes se van poniendo al dia de a uno
por corrida (no se suben varios de golpe salvo que corras el script a mano
varias veces).

- Probar la tarea ya mismo: `Start-ScheduledTask -TaskName "DailyGitHubUploader"`
- Ver su estado: `Get-ScheduledTaskInfo -TaskName "DailyGitHubUploader"`
- Eliminarla: `.\setup_task_scheduler.ps1 -Remove`

## Logs

Cada ejecucion (exitosa o fallida) queda registrada en `logs/uploader.log`
(rotacion diaria, se guardan ~180 dias). Revisar ahi ante cualquier duda o
fallo. La carpeta `logs/` esta en `.gitignore`.

## Estado / control de subidos

`state/upload_state.json` lleva el registro de que archivos ya se subieron,
cuales fallaron y cuantas veces, y cuales quedaron omitidos por superar los
reintentos. No hace falta tocarlo a mano, salvo que quieras:

- Reintentar un archivo omitido: quitarlo de la lista `"skipped"`.
- Reiniciar todo el proceso: borrar el archivo (se resubira todo desde cero).

Esta carpeta tambien esta en `.gitignore`.

## Que NO se sube a GitHub

`.gitignore` excluye:

- `config.local.json` (ruta local, usuario y token de GitHub)
- `state/` (rutas y nombres de tus archivos)
- `logs/` (rutas y nombres de tus archivos)

`config.example.json` si se sube: es solo una plantilla sin datos reales.

Nota: esto protege lo que vive en la carpeta de este programa (`Utilities`).
El propio `source_directory` (ej. tu carpeta de maquinas de HTB) se convierte
en su propio repositorio, con su propio remoto — es un repo aparte, no
depende de este `.gitignore`.

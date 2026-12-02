const TARJETAS = '.mascotas-presencia-pareja .mascota-presencia[data-mascota]';
const BOTON = 'button[data-mini-chat-toggle="true"]';

function actualizarBoton(tarjeta, boton, contraido) {
  tarjeta.classList.toggle('mini-chat-colapsado', contraido);
  const persona = tarjeta.dataset.mascota;
  boton.textContent = contraido ? '+' : '−';
  boton.title = (contraido ? 'Mostrar chat de ' : 'Minimizar chat de ') + persona;
  boton.setAttribute('aria-label', boton.title);
  boton.setAttribute('aria-expanded', String(!contraido));
}

export function instalarControlesMiniChat({ documentRef, windowRef, MutationObserverRef }) {
  if (!documentRef || !windowRef || !MutationObserverRef) throw new TypeError('Faltan referencias del navegador para los chats mini.');
  let trabajoActivo = false;

  function mejorarTarjeta(tarjeta) {
    const persona = tarjeta.dataset.mascota;
    if (persona !== 'Mini Clare' && persona !== 'Mini Leon') return;
    const identidad = tarjeta.querySelector('.mascota-presencia-identidad');
    if (!identidad) return;

    let boton = identidad.querySelector(BOTON);
    if (!boton) {
      boton = documentRef.createElement('button');
      boton.type = 'button';
      boton.className = 'mini-chat-fold';
      boton.dataset.miniChatToggle = 'true';
      boton.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        boton.dataset.manualDuranteTrabajo = String(trabajoActivo);
        actualizarBoton(tarjeta, boton, !tarjeta.classList.contains('mini-chat-colapsado'));
      });
      identidad.appendChild(boton);
    }

    const eleccionManual = trabajoActivo && boton.dataset.manualDuranteTrabajo === 'true';
    actualizarBoton(tarjeta, boton, (trabajoActivo && !eleccionManual) || tarjeta.classList.contains('mini-chat-colapsado'));
  }

  function mejorarTarjetas() {
    documentRef.querySelectorAll(TARJETAS).forEach(mejorarTarjeta);
  }

  function iniciarTrabajo() {
    trabajoActivo = true;
    documentRef.querySelectorAll(TARJETAS).forEach(tarjeta => {
      const boton = tarjeta.querySelector(BOTON);
      if (boton) {
        boton.dataset.manualDuranteTrabajo = 'false';
        actualizarBoton(tarjeta, boton, true);
      }
      else mejorarTarjeta(tarjeta);
    });
  }

  const alTerminarTrabajo = () => { trabajoActivo = false; };
  const observador = new MutationObserverRef(mejorarTarjetas);
  observador.observe(documentRef.body, { childList: true, subtree: true });
  mejorarTarjetas();
  windowRef.addEventListener('matick:work-start', iniciarTrabajo);
  windowRef.addEventListener('matick:work-end', alTerminarTrabajo);

  return {
    actualizar: mejorarTarjetas,
    contraer: iniciarTrabajo,
    disconnect() {
      observador.disconnect?.();
      windowRef.removeEventListener?.('matick:work-start', iniciarTrabajo);
      windowRef.removeEventListener?.('matick:work-end', alTerminarTrabajo);
    }
  };
}

if (typeof window !== 'undefined' && typeof document !== 'undefined' && typeof MutationObserver !== 'undefined') {
  instalarControlesMiniChat({ documentRef: document, windowRef: window, MutationObserverRef: MutationObserver });
}

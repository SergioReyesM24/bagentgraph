# Principios de diseño

- Prioriza mantenibilidad y baja complejidad. Mantén interfaces públicas pequeñas, simples y estables y oculta la implementación que las respalda.
- Define responsabilidades cohesivas alrededor de sus reglas. Mantén cada regla, validación e invariante en un solo lugar y evita que los detalles técnicos se propaguen a otros módulos.
- Prefiere operaciones semánticas que representen la intención del llamador y eviten estados inválidos o secuencias de llamadas frágiles. Mantén juntas las piezas que cambian juntas.
- Pasa dependencias explícitamente y conserva la lógica determinista independiente de sistemas externos cuando sea viable. Evita capas de paso, clases innecesarias, parámetros booleanos que cambien el comportamiento y abstracciones especulativas.
- Compara al menos dos enfoques para las decisiones relevantes y elige según el tamaño de la interfaz y la complejidad a largo plazo. Sigue las convenciones existentes cuando sean sólidas.
- Haz el cambio completo más acotado posible. Usa nombres claros y reserva los comentarios para restricciones, invariantes y decisiones que el código no pueda transmitir.
- Añade o actualiza pruebas para cambios de comportamiento. Mantén la exigencia de las pruebas, el tipado, las validaciones, las aserciones y las reglas de análisis.
- Antes de terminar, revisa el diff para detectar complejidad innecesaria, conocimiento duplicado, filtración de detalles, regresiones y cambios accidentales.

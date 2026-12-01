export function createFileSelectionHandler({
  validate,
  onStart,
  onValid,
  onInvalid,
  onError,
  disposeResult = () => {},
}) {
  let selectionVersion = 0;

  return async function handleFileSelection(file) {
    const version = ++selectionVersion;
    onStart(file);

    try {
      const result = await validate(file);
      if (version !== selectionVersion) {
        disposeResult(result);
        return;
      }

      if (!result.valid) {
        onInvalid(result);
        return;
      }

      onValid(file, result);
    } catch (error) {
      if (version === selectionVersion) onError(error);
    }
  };
}

"""A URL de retorno do TIDAL colada sem `http://` (o Safari a esconde na barra
de endereço) tem de funcionar igual à URL completa."""

import pytest

from qobuz_dl.api import tidal_source

pytestmark = pytest.mark.unit

RESTO = "localhost:43817/callback?code=temporary&state=expected"


@pytest.mark.parametrize(
    "colada",
    [
        f"http://{RESTO}",
        RESTO,
        f"  {RESTO}  ",
        f"'http://{RESTO}'",
        f"<{RESTO}>",
        "127.0.0.1:43817/callback?code=temporary&state=expected",
    ],
)
def test_aceita_url_com_ou_sem_esquema(colada):
    assert tidal_source.code_from_callback(colada, "expected") == "temporary"


def test_state_diferente_continua_recusado_sem_esquema():
    with pytest.raises(ValueError, match="state"):
        tidal_source.code_from_callback(RESTO, "outro")


@pytest.mark.parametrize(
    "colada",
    [
        "",
        "   ",
        "https://attacker.invalid/cb?code=x&state=expected",
        "attacker.invalid/cb?code=x&state=expected",
    ],
)
def test_host_fora_de_localhost_continua_recusado(colada):
    with pytest.raises(ValueError, match="localhost"):
        tidal_source.code_from_callback(colada, "expected")

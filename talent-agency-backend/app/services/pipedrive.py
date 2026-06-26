import logging
import unicodedata
from typing import Dict, List, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class PipedriveClient:
    def __init__(self) -> None:
        self.base_url = "https://api.pipedrive.com/v1"
        self.api_token = settings.PIPEDRIVE_API_TOKEN
        self._label_cache: Optional[Dict[int, str]] = None
        self._person_label_cache: Optional[Dict[int, str]] = None

    async def get_deal_labels(self) -> Dict[int, str]:
        if self._label_cache is not None:
            return self._label_cache
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/dealFields",
                    params={"api_token": self.api_token},
                )
                response.raise_for_status()
                fields = response.json().get("data") or []
            label_map: Dict[int, str] = {}
            for field in fields:
                if field.get("key") == "label":
                    for opt in field.get("options") or []:
                        label_map[int(opt["id"])] = opt["label"]
                    break
            self._label_cache = label_map
            return label_map
        except Exception as exc:
            logger.error("Error fetching deal label fields: %s", exc)
            return {}

    async def get_person_labels(self) -> Dict[int, str]:
        if self._person_label_cache is not None:
            return self._person_label_cache
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/personFields",
                    params={"api_token": self.api_token},
                )
                response.raise_for_status()
                fields = response.json().get("data") or []
            label_map: Dict[int, str] = {}
            for field in fields:
                if field.get("key") == "label":
                    for opt in field.get("options") or []:
                        label_map[int(opt["id"])] = opt["label"]
                    break
            self._person_label_cache = label_map
            return label_map
        except Exception as exc:
            logger.error("Error fetching person label fields: %s", exc)
            return {}

    async def get_deal(self, deal_id: int) -> Optional[dict]:
        logger.debug("Fetching deal %s from Pipedrive", deal_id)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/deals/{deal_id}",
                    params={"api_token": self.api_token},
                )
                response.raise_for_status()
                payload = response.json()
                deal_data = payload.get("data")
                if deal_data:
                    # Pipedrive sometimes returns person_id as {"value": 123}
                    raw = deal_data.get("person_id")
                    if isinstance(raw, dict):
                        deal_data["person_id"] = raw.get("value")
                return deal_data
        except Exception as exc:
            logger.error("Error fetching deal %s: %s", deal_id, exc)
            return None

    async def get_deal_products(self, deal_id: int) -> List[dict]:
        logger.debug("Fetching products for deal %s", deal_id)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/deals/{deal_id}/products",
                    params={"api_token": self.api_token},
                )
                response.raise_for_status()
                payload = response.json()
                return payload.get("data") or []
        except Exception as exc:
            logger.error("Error fetching products for deal %s: %s", deal_id, exc)
            return []

    async def get_deal_notes(self, deal_id: int) -> List[dict]:
        logger.debug("Fetching notes for deal %s", deal_id)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/notes",
                    params={"api_token": self.api_token, "deal_id": deal_id},
                )
                response.raise_for_status()
                payload = response.json()
                return payload.get("data") or []
        except Exception as exc:
            logger.error("Error fetching notes for deal %s: %s", deal_id, exc)
            return []

    async def get_person(self, person_id: int) -> Optional[dict]:
        logger.debug("Fetching person %s from Pipedrive", person_id)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/persons/{person_id}",
                    params={"api_token": self.api_token},
                )
                response.raise_for_status()
                payload = response.json()
                return payload.get("data")
        except Exception as exc:
            logger.error("Error fetching person %s: %s", person_id, exc)
            return None

    async def update_person_phone(self, person_id: int, phone: str) -> bool:
        logger.debug("Updating phone for person %s to %s", person_id, phone)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.put(
                    f"{self.base_url}/persons/{person_id}",
                    params={"api_token": self.api_token},
                    json={"phone": [{"value": phone, "primary": True, "label": "mobile"}]},
                )
                response.raise_for_status()
                return True
        except Exception as exc:
            logger.error("Error updating phone for person %s: %s", person_id, exc)
            return False

    @staticmethod
    def _normalize_label(text: str) -> str:
        """Normaliza un nombre de label para matching tolerante.

        Quita acentos, espacios, guiones y baja a minúsculas.
        "Mariana Sánchez" → "marianasanchez"
        "DS Y DW"         → "dsydw"
        """
        if not text:
            return ""
        nfkd = unicodedata.normalize("NFKD", text)
        no_accents = "".join(c for c in nfkd if not unicodedata.combining(c))
        return "".join(no_accents.lower().split()).replace("-", "").replace("_", "")

    async def resolve_person_label_id(self, label_name: str) -> Optional[int]:
        """Busca el ID del label en el catálogo de Person con matching tolerante.

        Retorna None si no encuentra match. Loggea WARNING en ese caso para que
        el equipo pueda unificar el catálogo de Person si aparece un talento nuevo.
        """
        if not label_name:
            return None
        catalog = await self.get_person_labels()
        if not catalog:
            return None

        target = self._normalize_label(label_name)

        # 1) Match exacto normalizado
        for label_id, name in catalog.items():
            if self._normalize_label(name) == target:
                return label_id

        # 2) Match por substring (e.g. "Don Silverio y Don Wicho" contiene "DS Y DW"? no,
        # pero "Mariana Sanchez Studio" sí contiene "Mariana Sanchez" — útil para variantes).
        for label_id, name in catalog.items():
            norm = self._normalize_label(name)
            if norm and (norm in target or target in norm):
                logger.info(
                    "Person label '%s' matched to '%s' (id=%s) via substring",
                    label_name, name, label_id,
                )
                return label_id

        logger.warning(
            "Person label '%s' not found in Person catalog. "
            "Available: %s. Unifica el catálogo en Pipedrive Settings → Labels.",
            label_name, list(catalog.values()),
        )
        return None

    async def update_person_label(self, person_id: int, label: str) -> bool:
        """Actualiza la etiqueta del Person en Pipedrive.

        Acepta el NOMBRE del label (no el ID). Resuelve el ID contra el catálogo
        de Person — que es distinto del de Deal — para tolerar diferencias de
        acento, mayúsculas, espacios, y alias entre catálogos.
        """
        logger.debug("Updating label for person %s to '%s'", person_id, label)

        label_id = await self.resolve_person_label_id(label)
        if label_id is None:
            logger.error(
                "Cannot update person %s: label '%s' not in Person catalog",
                person_id, label,
            )
            return False

        try:
            async with httpx.AsyncClient() as client:
                response = await client.put(
                    f"{self.base_url}/persons/{person_id}",
                    params={"api_token": self.api_token},
                    json={"label": label_id},
                )
                response.raise_for_status()
                logger.info(
                    "Label '%s' (id=%s) set on person %s",
                    label, label_id, person_id,
                )
                return True
        except Exception as exc:
            logger.error("Error updating label for person %s: %s", person_id, exc)
            return False

    async def add_product_to_deal(self, deal_id: int, product_name: str) -> bool:
        logger.debug("Adding product '%s' to deal %s", product_name, deal_id)
        try:
            async with httpx.AsyncClient() as client:
                search_resp = await client.get(
                    f"{self.base_url}/products/search",
                    params={"api_token": self.api_token, "term": product_name},
                )
                search_resp.raise_for_status()
                items = search_resp.json().get("data", {}).get("items") or []

            product_id: Optional[int] = None
            needle = product_name.lower()
            for item in items:
                name = (item.get("item") or {}).get("name") or ""
                if needle in name.lower():
                    product_id = (item.get("item") or {}).get("id")
                    break

            if product_id is None:
                logger.warning("Producto '%s' no encontrado en Pipedrive", product_name)
                return False

            async with httpx.AsyncClient() as client:
                add_resp = await client.post(
                    f"{self.base_url}/deals/{deal_id}/products",
                    params={"api_token": self.api_token},
                    json={"product_id": product_id, "item_price": 0, "quantity": 1},
                )
                add_resp.raise_for_status()
            logger.info("Product '%s' (id=%s) added to deal %s", product_name, product_id, deal_id)
            return True
        except Exception as exc:
            logger.error("Error adding product '%s' to deal %s: %s", product_name, deal_id, exc)
            return False

    async def search_persons_by_email(self, email: str) -> List[dict]:
        logger.debug("Searching persons by email: %s", email)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/persons/search",
                    params={
                        "api_token": self.api_token,
                        "term": email,
                        "fields": "email",
                    },
                )
                response.raise_for_status()
                payload = response.json()
                return payload.get("data", {}).get("items") or []
        except Exception as exc:
            logger.error("Error searching persons by email %s: %s", email, exc)
            return []

    async def search_persons_by_phone(self, phone: str) -> List[dict]:
        logger.debug("Searching persons by phone: %s", phone)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/persons/search",
                    params={
                        "api_token": self.api_token,
                        "term": phone,
                        "fields": "phone",
                    },
                )
                response.raise_for_status()
                payload = response.json()
                return payload.get("data", {}).get("items") or []
        except Exception as exc:
            logger.error("Error searching persons by phone %s: %s", phone, exc)
            return []

    async def add_deal_note(self, deal_id: int, content: str) -> bool:
        logger.debug("Adding note to deal %s", deal_id)
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.base_url}/notes",
                    params={"api_token": self.api_token},
                    json={"deal_id": deal_id, "content": content},
                )
                return response.status_code in (200, 201)
        except Exception as exc:
            logger.error("Error adding note to deal %s: %s", deal_id, exc)
            return False

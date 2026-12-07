import unittest
from unittest.mock import Mock, patch

from PIL import Image

from material_intelligence.api.vision import Detection, find_visual_matches, parse_detections


class GeminiVisionTests(unittest.TestCase):
    def test_scan_uses_shared_model_and_rescales_y_first_boxes(self):
        import base64
        import io
        from material_intelligence.api.vision import RoomScan, detect_room_items
        from material_intelligence.config import GEMINI_MODEL
        scan = RoomScan(items=[{"label": "chair", "box_2d": [200, 100, 800, 600]}])
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}), patch(
            "material_intelligence.api.vision.ChatGoogleGenerativeAI"
        ) as model:
            model.return_value.with_structured_output.return_value.invoke.return_value = scan
            items = detect_room_items(Image.new("RGB", (200, 100)))
        self.assertEqual(items, [Detection("chair", (20, 20, 120, 80))])
        self.assertEqual(model.call_args.kwargs["model"], GEMINI_MODEL)
        self.assertEqual(model.call_args.kwargs["api_key"], "test-key")
        invoke = model.return_value.with_structured_output.return_value.invoke
        data_url = invoke.call_args.args[0][1].content[1]["image_url"]["url"]
        with Image.open(io.BytesIO(base64.b64decode(data_url.split(",")[1]))) as image:
            self.assertEqual(image.size, (200, 100))

    def test_empty_scene_is_distinct_from_missing_response(self):
        from material_intelligence.api.vision import RoomScan, VisionError, detect_room_items
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test"}), patch(
            "material_intelligence.api.vision.ChatGoogleGenerativeAI"
        ) as model:
            invoke = model.return_value.with_structured_output.return_value.invoke
            invoke.return_value = RoomScan(items=[])
            self.assertEqual(detect_room_items(Image.new("RGB", (100, 50))), [])
            invoke.return_value = None
            with self.assertRaisesRegex(VisionError, "no usable detections"):
                detect_room_items(Image.new("RGB", (100, 50)))

    def test_missing_key_and_api_failure_are_actionable(self):
        from material_intelligence.api.vision import VisionError, detect_room_items, vision_available
        with patch.dict("os.environ", {"GEMINI_API_KEY": " "}), patch(
            "material_intelligence.api.vision.ChatGoogleGenerativeAI"
        ) as model:
            self.assertFalse(vision_available())
            with self.assertRaisesRegex(VisionError, "GEMINI_API_KEY"):
                detect_room_items(Image.new("RGB", (100, 50)))
            model.assert_not_called()
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test"}), patch(
            "material_intelligence.api.vision.ChatGoogleGenerativeAI"
        ) as model:
            self.assertTrue(vision_available())
            model.return_value.with_structured_output.return_value.invoke.side_effect = OSError("offline")
            with self.assertRaisesRegex(VisionError, "API quota and connectivity"):
                detect_room_items(Image.new("RGB", (100, 50)))

    def test_invalid_boxes_and_malformed_items_are_rejected(self):
        from pydantic import ValidationError
        from material_intelligence.api.vision import RoomScan
        for box in ([1, 2, 3], [0, -1, 500, 500], [0, 0, 1001, 500],
                    [500, 0, 100, 500], [0, 100, 500, 100], [True, 0, 500, 500]):
            with self.subTest(box=box), self.assertRaises(ValidationError):
                RoomScan(items=[{"label": "chair", "box_2d": box}])
        for payload in ({}, {"items": None}, {"items": [{"label": " ", "box_2d": [0, 0, 1000, 1000]}]}):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                RoomScan.model_validate(payload)


class VisionTests(unittest.TestCase):
    def test_resized_boxes_to_crops_and_truncated_response(self):
        output = '''```json
        [{"label": "lamp", "bbox_2d": [-5, 20, 45, 45]},
         {"label": "outside", "bbox_2d": [500, 2, 550, 20]},
         {"label": "invalid", "bbox_2d": [10.1, 1, 10.1, 30]},
         {"label": "degenerate", "bbox_2d": [30, 25, 10, 5]},
         {"label": "truncated", "bbox_2d": [2, 3'''
        self.assertEqual(parse_detections(output, (200, 80), (100, 40)), [
            Detection(label="lamp", box=(0, 40, 90, 80)),
        ])

    def test_google_lens_uses_uploaded_crop_id(self):
        uploaded = Mock()
        uploaded.json.return_value = {"image_id": "crop-id"}
        result = Mock()
        result.json.return_value = {"visual_matches": [
            {"title": "Pendant lamp", "link": "https://example.com/pendant", "source": "Example"},
        ]}
        with patch("material_intelligence.api.vision.requests.post", return_value=uploaded) as post, patch(
            "material_intelligence.api.vision.requests.get", return_value=result
        ) as get:
            matches = find_visual_matches(Image.new("RGB", (30, 40)), "pendant", api_key="test")
        self.assertEqual(post.call_args.kwargs["files"]["image"][2], "image/jpeg")
        self.assertEqual(get.call_args.kwargs["params"]["image_id"], "crop-id")
        self.assertEqual(get.call_args.kwargs["params"]["q"], "pendant")
        self.assertEqual(matches[0].url, "https://example.com/pendant")

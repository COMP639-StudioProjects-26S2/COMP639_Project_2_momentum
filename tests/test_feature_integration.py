import unittest

from momentum import create_app


class FeatureIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def test_one_app_registers_project_features_without_demo_routes(self):
        rules = {rule.rule for rule in self.app.url_map.iter_rules()}
        self.assertIn("/projects/<int:project_id>", rules)
        self.assertIn("/projects/<int:project_id>/time-entries", rules)
        self.assertIn("/projects/<int:project_id>/members", rules)
        self.assertIn("/subscription/purchase", rules)
        self.assertIn("/subscription/purchase/confirm", rules)
        self.assertIn("/subscription/manage", rules)
        self.assertIn("/subscription/manage/cancel", rules)
        self.assertNotIn("/scrum-49", rules)
        self.assertNotIn("/scrum-63", rules)

    def test_production_urls_have_one_handler_per_http_method(self):
        """Prevent story blueprints from shadowing canonical project routes."""
        route_methods = [
            (method, rule.rule)
            for rule in self.app.url_map.iter_rules()
            for method in rule.methods - {"HEAD", "OPTIONS"}
        ]
        self.assertEqual(len(route_methods), len(set(route_methods)))

    def test_authenticated_home_redirects_to_the_shared_project_flow(self):
        with self.client.session_transaction() as session:
            session["user_id"] = 1
            session["username"] = "demo_user_01"
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/projects/")


if __name__ == "__main__":
    unittest.main()

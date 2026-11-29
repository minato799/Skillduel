import os
from kivy.app import App
from kivy.uix.label import Label
from kivy.uix.boxlayout import BoxLayout
from kivy.core.text import LabelBase

# 测试字体加载
try:
    BASE = os.path.dirname(os.path.abspath(__file__))
    FONT = os.path.join(BASE, "cjk.ttf")
    if os.path.exists(FONT):
        LabelBase.register(name="Roboto", fn_regular=FONT)
except Exception as e:
    print("Font Error:", e)

class TestApp(App):
    def build(self):
        layout = BoxLayout(orientation='vertical')
        layout.add_widget(Label(text="启动成功！\n你好，安卓！", font_size='30sp'))
        return layout

if __name__ == "__main__":
    TestApp().run()

import asyncio
import aiohttp
import json
import struct
import gzip
import uuid
import logging
import os
from dotenv import load_dotenv
import subprocess
from typing import Optional, List, Dict, Any, Tuple, AsyncGenerator
import threading
import wx
import time
import queue
import tempfile
import sounddevice as sd
import soundfile as sf
import numpy as np

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('run.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# 常量定义
DEFAULT_SAMPLE_RATE = 16000

class ProtocolVersion:
    V1 = 0b0001

class MessageType:
    CLIENT_FULL_REQUEST = 0b0001
    CLIENT_AUDIO_ONLY_REQUEST = 0b0010
    SERVER_FULL_RESPONSE = 0b1001
    SERVER_ERROR_RESPONSE = 0b1111

class MessageTypeSpecificFlags:
    NO_SEQUENCE = 0b0000
    POS_SEQUENCE = 0b0001
    NEG_SEQUENCE = 0b0010
    NEG_WITH_SEQUENCE = 0b0011

class SerializationType:
    NO_SERIALIZATION = 0b0000
    JSON = 0b0001

class CompressionType:
    GZIP = 0b0001


load_dotenv()
APP_KEY = os.getenv("APP_KEY")
ACCESS_KEY = os.getenv("ACCESS_KEY")

class CommonUtils:
    @staticmethod
    def gzip_compress(data: bytes) -> bytes:
        return gzip.compress(data)

    @staticmethod
    def gzip_decompress(data: bytes) -> bytes:
        return gzip.decompress(data)

    @staticmethod
    def judge_wav(data: bytes) -> bool:
        if len(data) < 44:
            return False
        return data[:4] == b'RIFF' and data[8:12] == b'WAVE'

    @staticmethod
    def convert_wav_with_path(audio_path: str, sample_rate: int = DEFAULT_SAMPLE_RATE) -> bytes:
        try:
            cmd = [
                "ffmpeg", "-v", "quiet", "-y", "-i", audio_path,
                "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(sample_rate),
                "-f", "wav", "-"
            ]
            result = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            
            # 尝试删除原始文件
            try:
                os.remove(audio_path)
            except OSError as e:
                logger.warning(f"Failed to remove original file: {e}")
                
            return result.stdout
        except subprocess.CalledProcessError as e:
            logger.error(f"FFmpeg conversion failed: {e.stderr.decode()}")
            raise RuntimeError(f"Audio conversion failed: {e.stderr.decode()}")

    @staticmethod
    def read_wav_info(data: bytes) -> Tuple[int, int, int, int, bytes]:
        if len(data) < 44:
            raise ValueError("Invalid WAV file: too short")
            
        # 解析WAV头
        chunk_id = data[:4]
        if chunk_id != b'RIFF':
            raise ValueError("Invalid WAV file: not RIFF format")
            
        format_ = data[8:12]
        if format_ != b'WAVE':
            raise ValueError("Invalid WAV file: not WAVE format")
            
        # 解析fmt子块
        audio_format = struct.unpack('<H', data[20:22])[0]
        num_channels = struct.unpack('<H', data[22:24])[0]
        sample_rate = struct.unpack('<I', data[24:28])[0]
        bits_per_sample = struct.unpack('<H', data[34:36])[0]
        
        # 查找data子块
        pos = 36
        while pos < len(data) - 8:
            subchunk_id = data[pos:pos+4]
            subchunk_size = struct.unpack('<I', data[pos+4:pos+8])[0]
            if subchunk_id == b'data':
                wave_data = data[pos+8:pos+8+subchunk_size]
                return (
                    num_channels,
                    bits_per_sample // 8,
                    sample_rate,
                    subchunk_size // (num_channels * (bits_per_sample // 8)),
                    wave_data
                )
            pos += 8 + subchunk_size
            
        raise ValueError("Invalid WAV file: no data subchunk found")

class AsrRequestHeader:
    def __init__(self):
        self.message_type = MessageType.CLIENT_FULL_REQUEST
        self.message_type_specific_flags = MessageTypeSpecificFlags.POS_SEQUENCE
        self.serialization_type = SerializationType.JSON
        self.compression_type = CompressionType.GZIP
        self.reserved_data = bytes([0x00])

    def with_message_type(self, message_type: int) -> 'AsrRequestHeader':
        self.message_type = message_type
        return self

    def with_message_type_specific_flags(self, flags: int) -> 'AsrRequestHeader':
        self.message_type_specific_flags = flags
        return self

    def with_serialization_type(self, serialization_type: int) -> 'AsrRequestHeader':
        self.serialization_type = serialization_type
        return self

    def with_compression_type(self, compression_type: int) -> 'AsrRequestHeader':
        self.compression_type = compression_type
        return self

    def with_reserved_data(self, reserved_data: bytes) -> 'AsrRequestHeader':
        self.reserved_data = reserved_data
        return self

    def to_bytes(self) -> bytes:
        header = bytearray()
        header.append((ProtocolVersion.V1 << 4) | 1)
        header.append((self.message_type << 4) | self.message_type_specific_flags)
        header.append((self.serialization_type << 4) | self.compression_type)
        header.extend(self.reserved_data)
        return bytes(header)

    @staticmethod
    def default_header() -> 'AsrRequestHeader':
        return AsrRequestHeader()

class RequestBuilder:
    @staticmethod
    def new_auth_headers() -> Dict[str, str]:
        reqid = str(uuid.uuid4())
        return {
            "X-Api-Resource-Id": "volc.bigasr.sauc.duration",
            "X-Api-Request-Id": reqid,
            "X-Api-Access-Key": ACCESS_KEY,
            "X-Api-App-Key": APP_KEY
        }

    @staticmethod
    def new_full_client_request(seq: int) -> bytes:  # 添加seq参数
        header = AsrRequestHeader.default_header() \
            .with_message_type_specific_flags(MessageTypeSpecificFlags.POS_SEQUENCE)
        
        payload = {
            "user": {
                "uid": "demo_uid"
            },
            "audio": {
                "format": "wav",
                "codec": "raw",
                "rate": 16000,
                "bits": 16,
                "channel": 1
            },
            "request": {
                "model_name": "bigmodel",
                "enable_itn": True,
                "enable_punc": True,
                "enable_ddc": True,
                "show_utterances": True,
                "enable_nonstream": False
            }
        }
        
        payload_bytes = json.dumps(payload).encode('utf-8')
        compressed_payload = CommonUtils.gzip_compress(payload_bytes)
        payload_size = len(compressed_payload)
        
        request = bytearray()
        request.extend(header.to_bytes())
        request.extend(struct.pack('>i', seq))  # 使用传入的seq
        request.extend(struct.pack('>I', payload_size))
        request.extend(compressed_payload)
        
        return bytes(request)

    @staticmethod
    def new_audio_only_request(seq: int, segment: bytes, is_last: bool = False) -> bytes:
        header = AsrRequestHeader.default_header()
        if is_last:  # 最后一个包特殊处理
            header.with_message_type_specific_flags(MessageTypeSpecificFlags.NEG_WITH_SEQUENCE)
            seq = -seq  # 设为负值
        else:
            header.with_message_type_specific_flags(MessageTypeSpecificFlags.POS_SEQUENCE)
        header.with_message_type(MessageType.CLIENT_AUDIO_ONLY_REQUEST)
        
        request = bytearray()
        request.extend(header.to_bytes())
        request.extend(struct.pack('>i', seq))
        
        compressed_segment = CommonUtils.gzip_compress(segment)
        request.extend(struct.pack('>I', len(compressed_segment)))
        request.extend(compressed_segment)
        
        return bytes(request)

class AsrResponse:
    def __init__(self):
        self.code = 0
        self.event = 0
        self.is_last_package = False
        self.payload_sequence = 0
        self.payload_size = 0
        self.payload_msg = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "event": self.event,
            "is_last_package": self.is_last_package,
            "payload_sequence": self.payload_sequence,
            "payload_size": self.payload_size,
            "payload_msg": self.payload_msg
        }

class ResponseParser:
    @staticmethod
    def parse_response(msg: bytes) -> AsrResponse:
        response = AsrResponse()
        
        header_size = msg[0] & 0x0f
        message_type = msg[1] >> 4
        message_type_specific_flags = msg[1] & 0x0f
        serialization_method = msg[2] >> 4
        message_compression = msg[2] & 0x0f
        
        payload = msg[header_size*4:]
        
        # 解析message_type_specific_flags
        if message_type_specific_flags & 0x01:
            response.payload_sequence = struct.unpack('>i', payload[:4])[0]
            payload = payload[4:]
        if message_type_specific_flags & 0x02:
            response.is_last_package = True
        if message_type_specific_flags & 0x04:
            response.event = struct.unpack('>i', payload[:4])[0]
            payload = payload[4:]
            
        # 解析message_type
        if message_type == MessageType.SERVER_FULL_RESPONSE:
            response.payload_size = struct.unpack('>I', payload[:4])[0]
            payload = payload[4:]
        elif message_type == MessageType.SERVER_ERROR_RESPONSE:
            response.code = struct.unpack('>i', payload[:4])[0]
            response.payload_size = struct.unpack('>I', payload[4:8])[0]
            payload = payload[8:]
            
        if not payload:
            return response
            
        # 解压缩
        if message_compression == CompressionType.GZIP:
            try:
                payload = CommonUtils.gzip_decompress(payload)
            except Exception as e:
                logger.error(f"Failed to decompress payload: {e}")
                return response
                
        # 解析payload
        try:
            if serialization_method == SerializationType.JSON:
                response.payload_msg = json.loads(payload.decode('utf-8'))
        except Exception as e:
            logger.error(f"Failed to parse payload: {e}")
            
        return response

class AsrWsClient:
    def __init__(self, url: str, segment_duration: int = 200):
        self.seq = 1
        self.url = url
        self.segment_duration = segment_duration
        self.conn = None
        self.session = None  # 添加session引用

    async def __aenter__(self):
        self.session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc, tb):
        if self.conn and not self.conn.closed:
            await self.conn.close()
        if self.session and not self.session.closed:
            await self.session.close()
        
    async def read_audio_data(self, file_path: str) -> bytes:
        try:
            with open(file_path, 'rb') as f:
                content = f.read()
                
            if not CommonUtils.judge_wav(content):
                logger.info("Converting audio to WAV format...")
                content = CommonUtils.convert_wav_with_path(file_path, DEFAULT_SAMPLE_RATE)
                
            return content
        except Exception as e:
            logger.error(f"Failed to read audio data: {e}")
            raise
            
    def get_segment_size(self, content: bytes) -> int:
        try:
            channel_num, samp_width, frame_rate, _, _ = CommonUtils.read_wav_info(content)[:5]
            size_per_sec = channel_num * samp_width * frame_rate
            segment_size = size_per_sec * self.segment_duration // 1000
            return segment_size
        except Exception as e:
            logger.error(f"Failed to calculate segment size: {e}")
            raise
            
    async def create_connection(self) -> None:
        headers = RequestBuilder.new_auth_headers()
        try:
            self.conn = await self.session.ws_connect(  # 使用self.session
                self.url,
                headers=headers
            )
            logger.info(f"Connected to {self.url}")
        except Exception as e:
            logger.error(f"Failed to connect to WebSocket: {e}")
            raise
            
    async def send_full_client_request(self) -> None:
        request = RequestBuilder.new_full_client_request(self.seq)
        self.seq += 1  # 发送后递增
        try:
            await self.conn.send_bytes(request)
            logger.info(f"Sent full client request with seq: {self.seq-1}")
            
            msg = await self.conn.receive()
            if msg.type == aiohttp.WSMsgType.BINARY:
                response = ResponseParser.parse_response(msg.data)
                logger.info(f"Received response: {response.to_dict()}")
            else:
                logger.error(f"Unexpected message type: {msg.type}")
        except Exception as e:
            logger.error(f"Failed to send full client request: {e}")
            raise
            
    async def send_messages(self, segment_size: int, content: bytes) -> AsyncGenerator[None, None]:
        audio_segments = self.split_audio(content, segment_size)
        total_segments = len(audio_segments)
        
        for i, segment in enumerate(audio_segments):
            is_last = (i == total_segments - 1)
            request = RequestBuilder.new_audio_only_request(
                self.seq, 
                segment,
                is_last=is_last
            )
            await self.conn.send_bytes(request)
            logger.info(f"Sent audio segment with seq: {self.seq} (last: {is_last})")
            
            if not is_last:
                self.seq += 1
                
            await asyncio.sleep(self.segment_duration / 1000) # 逐个发送，间隔时间模拟实时流
            # 让出控制权，允许接受消息
            yield
            
    async def recv_messages(self) -> AsyncGenerator[AsrResponse, None]:
        try:
            async for msg in self.conn:
                if msg.type == aiohttp.WSMsgType.BINARY:
                    response = ResponseParser.parse_response(msg.data)
                    yield response
                    
                    if response.is_last_package or response.code != 0:
                        break
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.error(f"WebSocket error: {msg.data}")
                    break
                elif msg.type == aiohttp.WSMsgType.CLOSED:
                    logger.info("WebSocket connection closed")
                    break
        except Exception as e:
            logger.error(f"Error receiving messages: {e}")
            raise
            
    async def start_audio_stream(self, segment_size: int, content: bytes) -> AsyncGenerator[AsrResponse, None]:
        async def sender():
            async for _ in self.send_messages(segment_size, content):
                pass
                
        # 启动发送和接收任务
        sender_task = asyncio.create_task(sender())
        
        try:
            async for response in self.recv_messages():
                yield response
        finally:
            sender_task.cancel()
            try:
                await sender_task
            except asyncio.CancelledError:
                pass
                
    @staticmethod
    def split_audio(data: bytes, segment_size: int) -> List[bytes]:
        if segment_size <= 0:
            return []
            
        segments = []
        for i in range(0, len(data), segment_size):
            end = i + segment_size
            if end > len(data):
                end = len(data)
            segments.append(data[i:end])
        return segments
        
    async def execute(self, file_path: str) -> AsyncGenerator[AsrResponse, None]:
        if not file_path:
            raise ValueError("File path is empty")
            
        if not self.url:
            raise ValueError("URL is empty")
            
        self.seq = 1
        
        try:
            # 1. 读取音频文件
            content = await self.read_audio_data(file_path)
            
            # 2. 计算分段大小
            segment_size = self.get_segment_size(content)
            
            # 3. 创建WebSocket连接
            await self.create_connection()
            
            # 4. 发送完整客户端请求
            await self.send_full_client_request()
            
            # 5. 启动音频流处理
            async for response in self.start_audio_stream(segment_size, content):
                yield response
                
        except Exception as e:
            logger.error(f"Error in ASR execution: {e}")
            raise
        finally:
            if self.conn:
                await self.conn.close()

# -------------------- wxPython UI --------------------
class WxLogHandler(logging.Handler):
    def __init__(self, append_func):
        super().__init__()
        self.append = append_func

    def emit(self, record):
        try:
            msg = self.format(record)
            self.append(msg)
        except Exception:
            pass


class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title="Doubao ASR", size=(820, 600))
        panel = wx.Panel(self)

        # Controls
        url_choices = [
            "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel",
            "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async",
            "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream",
        ]
        default_url = url_choices[-1]
        self.cbo_url = wx.ComboBox(panel, value=default_url, choices=url_choices, style=wx.CB_DROPDOWN)
        self.cbo_url.SetMinSize((600, -1))
        self.spin_seg = wx.SpinCtrl(panel, min=20, max=2000, initial=200)
        self.txt_file = wx.TextCtrl(panel, style=wx.TE_READONLY)
        self.btn_browse = wx.Button(panel, label="选择文件…")
        self.btn_start = wx.Button(panel, label="开始识别")
        self.btn_start.Enable(bool(APP_KEY and ACCESS_KEY))
        self.txt_output = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_READONLY)

        # Recording controls
        self.btn_rec = wx.Button(panel, label="开始录音")
        self.btn_stop = wx.Button(panel, label="停止录音")
        self.btn_stop.Enable(False)
        self.lst_records = wx.ListCtrl(panel, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self.lst_records.InsertColumn(0, "文件", width=520)
        self.lst_records.InsertColumn(1, "时长(s)", width=100)
        self.btn_play = wx.Button(panel, label="播放选中")
        self.btn_delete = wx.Button(panel, label="删除选中")
        self.btn_recognize_sel = wx.Button(panel, label="识别选中")

        # Layout
        sizer = wx.BoxSizer(wx.VERTICAL)

        row1 = wx.BoxSizer(wx.HORIZONTAL)
        row1.Add(wx.StaticText(panel, label="服务地址"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        row1.Add(self.cbo_url, 1, wx.EXPAND)

        row2 = wx.BoxSizer(wx.HORIZONTAL)
        row2.Add(wx.StaticText(panel, label="分段时长(ms)"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        row2.Add(self.spin_seg, 0)

        row3 = wx.BoxSizer(wx.HORIZONTAL)
        row3.Add(wx.StaticText(panel, label="音频文件"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        row3.Add(self.txt_file, 1, wx.EXPAND | wx.RIGHT, 8)
        row3.Add(self.btn_browse, 0)

        sizer.Add(row1, 0, wx.ALL | wx.EXPAND, 12)
        sizer.Add(row2, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        sizer.Add(row3, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        sizer.Add(self.btn_start, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        rec_row = wx.BoxSizer(wx.HORIZONTAL)
        rec_row.Add(self.btn_rec, 0, wx.RIGHT, 8)
        rec_row.Add(self.btn_stop, 0, wx.RIGHT, 8)
        rec_row.Add(self.btn_play, 0, wx.RIGHT, 8)
        rec_row.Add(self.btn_delete, 0, wx.RIGHT, 8)
        rec_row.Add(self.btn_recognize_sel, 0)
        sizer.Add(rec_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        sizer.Add(wx.StaticText(panel, label="录音列表"), 0, wx.LEFT | wx.RIGHT, 12)
        sizer.Add(self.lst_records, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        sizer.Add(wx.StaticText(panel, label="输出"), 0, wx.LEFT | wx.RIGHT, 12)
        sizer.Add(self.txt_output, 1, wx.ALL | wx.EXPAND, 12)
        panel.SetSizer(sizer)

        # Logging to UI
        ui_handler = WxLogHandler(lambda m: wx.CallAfter(self.append_output, m))
        ui_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        logging.getLogger().addHandler(ui_handler)

        # Events
        self.btn_browse.Bind(wx.EVT_BUTTON, self.on_browse)
        self.btn_start.Bind(wx.EVT_BUTTON, self.on_start)
        self.btn_rec.Bind(wx.EVT_BUTTON, self.on_rec_start)
        self.btn_stop.Bind(wx.EVT_BUTTON, self.on_rec_stop)
        self.btn_play.Bind(wx.EVT_BUTTON, self.on_play_selected)
        self.btn_delete.Bind(wx.EVT_BUTTON, self.on_delete_selected)
        self.btn_recognize_sel.Bind(wx.EVT_BUTTON, self.on_recognize_selected)

        # Key tips
        if not (APP_KEY and ACCESS_KEY):
            self.append_output("未检测到 APP_KEY/ACCESS_KEY，请在项目根目录创建 .env 或设置系统环境变量。")

        # Recorder state
        self._recorder = Recorder()
        self._recordings: list[Recording] = []

    def append_output(self, text: str):
        self.txt_output.AppendText(text + "\n")

    def on_browse(self, event):
        with wx.FileDialog(self, "选择音频文件", wildcard="音频文件 (*.wav;*.mp3;*.m4a;*.flac)|*.wav;*.mp3;*.m4a;*.flac|所有文件 (*.*)|*.*",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.txt_file.SetValue(dlg.GetPath())

    def on_start(self, event):
        file_path = self.txt_file.GetValue().strip()
        url = self.cbo_url.GetValue().strip()
        seg = int(self.spin_seg.GetValue())

        if not APP_KEY or not ACCESS_KEY:
            wx.MessageBox(
                "请先配置 APP_KEY 和 ACCESS_KEY（.env 或系统环境变量）",
                "缺少凭据",
                wx.OK | wx.ICON_WARNING,
            )
            return

        if not file_path:
            wx.MessageBox("请选择音频文件", "提示", wx.OK | wx.ICON_INFORMATION)
            return

        if not os.path.exists(file_path):
            wx.MessageBox("文件不存在", "错误", wx.OK | wx.ICON_ERROR)
            return

        self.btn_start.Enable(False)
        self.append_output(f"开始处理: {file_path}")

        def worker():
            try:
                asyncio.run(self.run_asr(url, seg, file_path))
            except Exception as e:
                wx.CallAfter(self.append_output, f"运行失败: {e}")
            finally:
                wx.CallAfter(self.btn_start.Enable, True)

        threading.Thread(target=worker, daemon=True).start()

    async def run_asr(self, url: str, seg: int, file_path: str):
        async with AsrWsClient(url, seg) as client:
            try:
                async for response in client.execute(file_path):
                    wx.CallAfter(self.append_output, json.dumps(response.to_dict(), ensure_ascii=False))
            except Exception as e:
                wx.CallAfter(self.append_output, f"ASR 处理失败: {e}")

    # ------- Recording features -------
    def on_rec_start(self, event):
        try:
            self._recorder.start()
            self.btn_rec.Enable(False)
            self.btn_stop.Enable(True)
            self.append_output("开始录音…")
        except Exception as e:
            self.append_output(f"无法开始录音: {e}")

    def on_rec_stop(self, event):
        try:
            path, duration = self._recorder.stop_and_save()
            self.btn_rec.Enable(True)
            self.btn_stop.Enable(False)
            self.append_output(f"录音已保存: {path} ({duration:.2f}s)")
            index = self.lst_records.InsertItem(self.lst_records.GetItemCount(), path)
            self.lst_records.SetItem(index, 1, f"{duration:.2f}")
            self._recordings.append(Recording(path=path, duration=duration))
        except Exception as e:
            self.append_output(f"停止录音失败: {e}")

    def _get_selected_recording(self) -> Optional['Recording']:
        idx = self.lst_records.GetFirstSelected()
        if idx == -1:
            return None
        return self._recordings[idx]

    def on_play_selected(self, event):
        rec = self._get_selected_recording()
        if not rec:
            wx.MessageBox("请先选择一条录音", "提示", wx.OK | wx.ICON_INFORMATION)
            return
        try:
            data, sr = sf.read(rec.path, dtype='float32')
            sd.play(data, sr)
            self.append_output(f"播放: {rec.path}")
        except Exception as e:
            self.append_output(f"播放失败: {e}")

    def on_delete_selected(self, event):
        idx = self.lst_records.GetFirstSelected()
        if idx == -1:
            wx.MessageBox("请先选择一条录音", "提示", wx.OK | wx.ICON_INFORMATION)
            return
        rec = self._recordings[idx]
        try:
            if os.path.exists(rec.path):
                os.remove(rec.path)
            self.lst_records.DeleteItem(idx)
            del self._recordings[idx]
            self.append_output(f"已删除: {rec.path}")
        except Exception as e:
            self.append_output(f"删除失败: {e}")

    def on_recognize_selected(self, event):
        rec = self._get_selected_recording()
        if not rec:
            wx.MessageBox("请先选择一条录音", "提示", wx.OK | wx.ICON_INFORMATION)
            return
        # 直接调用已有逻辑
        self.txt_file.SetValue(rec.path)
        self.on_start(None)


# ------- Recording implementation -------
class Recording:
    def __init__(self, path: str, duration: float):
        self.path = path
        self.duration = duration


class Recorder:
    def __init__(self, samplerate: int = 16000, channels: int = 1):
        self.samplerate = samplerate
        self.channels = channels
        self._q: queue.Queue = queue.Queue()
        self._stream: Optional[sd.InputStream] = None
        self._start_time: Optional[float] = None

    def start(self):
        if self._stream is not None:
            raise RuntimeError("录音已在进行中")

        def callback(indata, frames, time_info, status):
            if status:
                # 将状态也写入日志
                logger.warning(f"录音状态: {status}")
            self._q.put(indata.copy())

        self._q = queue.Queue()
        self._stream = sd.InputStream(
            samplerate=self.samplerate,
            channels=self.channels,
            dtype='float32',
            callback=callback,
        )
        self._stream.start()
        self._start_time = time.time()

    def stop_and_save(self) -> Tuple[str, float]:
        if self._stream is None:
            raise RuntimeError("没有正在进行的录音")

        self._stream.stop()
        self._stream.close()
        self._stream = None
        duration = time.time() - (self._start_time or time.time())
        self._start_time = None

        # 将队列中的块拼接并保存为 wav
        frames = []
        while not self._q.empty():
            frames.append(self._q.get())
        if not frames:
            raise RuntimeError("无有效录音数据")

        data = np.concatenate(frames, axis=0) if len(frames) > 1 else frames[0]
        # 保存到临时目录
        fd, path = tempfile.mkstemp(suffix='.wav', prefix='rec_', text=False)
        os.close(fd)
        sf.write(path, data, self.samplerate)
        return path, max(0.01, duration)


def main():
    app = wx.App(False)
    frame = MainFrame()
    frame.Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
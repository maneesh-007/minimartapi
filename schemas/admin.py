from pydantic import BaseModel

class AdminLogin(BaseModel):

    email:str
    password:str

class AdminRegister(BaseModel):

    name:str
    phone_number:str
    email:str
    password:str


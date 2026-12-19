from pathlib import Path
from typing import Optional
import os
import boto3
from beanie import PydanticObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from models.nosql.category import Category
from models.nosql.product import Product
from schemas.product import CreateProduct
from utility import create_uuid, get_current_admin

S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL", "http://localhost:4566")
S3_BUCKET = os.getenv("S3_BUCKET", "products-bucket")
S3_REGION = os.getenv("S3_REGION", "us-east-1")
LOCAL_S3_DIR = Path(os.path.expanduser("~")) / "Downloads" / "S3"

s3_client = boto3.client(
    "s3",
    endpoint_url=S3_ENDPOINT_URL,
    region_name=S3_REGION,
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
)

product_routes = APIRouter(
    prefix="/product",
    tags=["Product Route"],
)


def _parse_object_id(product_id: str) -> PydanticObjectId:
    try:
        return PydanticObjectId(product_id)
    except (ValueError, InvalidId):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid product ID format.",
        )


async def _upload_product_image(image: UploadFile) -> str:
    img_uuid = create_uuid()
    ext = Path(image.filename or "").suffix.lower()
    object_key = f"products/{img_uuid}{ext}"
    content = await image.read()

    try:
        s3_client.put_object(
            Bucket=S3_BUCKET,
            Key=object_key,
            Body=content,
            ContentType=image.content_type or "application/octet-stream",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"S3 upload failed: {exc}",
        )

    local_file_path = LOCAL_S3_DIR / object_key
    local_file_path.parent.mkdir(parents=True, exist_ok=True)
    local_file_path.write_bytes(content)

    return f"{S3_ENDPOINT_URL}/{S3_BUCKET}/{object_key}"


@product_routes.post("/add")
async def add_product(
    name: str = Form(...),
    price: float = Form(...),
    originalPrice: float = Form(0.0),
    category: str = Form(""),
    status: bool = Form(...),
    rating: float = Form(0.0),
    reviews: int = Form(0),
    badge: str = Form(""),
    description: str = Form(""),
    image: Optional[UploadFile] = File(None),
    admin: dict = Depends(get_current_admin),
):
    image_url = ""
    if image and image.filename:
        image_url = await _upload_product_image(image)

    new_product = Product(
        name=name,
        price=price,
        status=status,
        description=description,
        originalPrice=originalPrice,
        category=category,
        rating=rating,
        reviews=reviews,
        badge=badge,
        image=image_url,
    )

    await new_product.insert()
    return new_product


@product_routes.put("/update/{product_id}")
async def update_product(
    product_id: str,
    name: Optional[str] = Form(None),
    price: Optional[float] = Form(None),
    originalPrice: Optional[float] = Form(None),
    category: Optional[str] = Form(None),
    status: Optional[bool] = Form(None),
    is_featured: Optional[bool] = Form(None),
    rating: Optional[float] = Form(None),
    reviews: Optional[int] = Form(None),
    badge: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    admin: dict = Depends(get_current_admin),
):
    oid = _parse_object_id(product_id)
    product = await Product.get(oid)
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )

    if name is not None:
        product.name = name
    if price is not None:
        product.price = price
    if originalPrice is not None:
        product.originalPrice = originalPrice
    if category is not None:
        product.category = category
    if status is not None:
        product.status = status
    if is_featured is not None:
        product.is_featured = is_featured
    if rating is not None:
        product.rating = rating
    if reviews is not None:
        product.reviews = reviews
    if badge is not None:
        product.badge = badge
    if description is not None:
        product.description = description

    if image and image.filename:
        product.image = await _upload_product_image(image)

    await product.save()
    return product


@product_routes.get("/all-products")
async def all_products():
    return await Product.find_all().sort("-created_at").to_list()


@product_routes.post("/category-add")
async def add_category(name: str = Form(...)):
    new_category = Category(name=name)
    await new_category.insert()
    return new_category


@product_routes.get("/all-category")
async def all_categories():
    return await Category.find_all().to_list()


@product_routes.get("/fashion-products")
async def get_fashion_products():
    return await Product.find(
        {"category": {"$in": ["Dress", "Apparel & Fashion"]}}
    ).to_list()


@product_routes.get("/featured")
async def get_featured_products():
    return await Product.find(
        {"is_featured": True, "status": True}
    ).to_list()


@product_routes.get("/category-breakdown")
async def get_category_breakdown():
    products = await Product.find_all().to_list()
    counts: dict[str, int] = {}
    for product in products:
        cat = (product.category or "").strip() or "Books & Other"
        counts[cat] = counts.get(cat, 0) + 1

    categories = [
        {"category": cat, "count": count}
        for cat, count in sorted(counts.items(), key=lambda x: x[1], reverse=True)
    ]
    return {
        "total_products": len(products),
        "categories": categories,
    }


@product_routes.post("/total-products")
async def get_total_products(admin: dict = Depends(get_current_admin)):
    total = await Product.find_all().count()
    return {"total_products": total}


@product_routes.get("/{product_id}")
async def get_product(product_id: str):
    oid = _parse_object_id(product_id)
    product = await Product.get(oid)
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )
    return product